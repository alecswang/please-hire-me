from __future__ import annotations

import contextlib
import fcntl
import json
from itertools import islice
import os
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import DEFAULTS, FACTS, REQUIRED, validate_fact, validate_settings, read_settings
from .util import Blocked, atomic_json, company_normalizer, digest, now, private_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_metadata (id INTEGER PRIMARY KEY CHECK(id=1),fingerprint TEXT NOT NULL,schema_version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS question_contexts (id TEXT PRIMARY KEY,context TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS field_bindings_v2 (id TEXT PRIMARY KEY,context TEXT NOT NULL,
 fact_key TEXT,template_id TEXT,source_revision INTEGER NOT NULL,rule_version INTEGER NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS option_mappings (id TEXT PRIMARY KEY,fact_key TEXT NOT NULL,fact_revision INTEGER NOT NULL,
 value TEXT NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS model_abstentions (id TEXT PRIMARY KEY,method TEXT NOT NULL,label TEXT NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_holds (job_id TEXT PRIMARY KEY,category TEXT NOT NULL,reason TEXT NOT NULL,
 dependency TEXT NOT NULL,retry_count INTEGER NOT NULL,retry_at REAL,evidence TEXT NOT NULL,updated TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS job_notes (job_id TEXT PRIMARY KEY,body TEXT NOT NULL,
 revision INTEGER NOT NULL,updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS saved_views (id TEXT PRIMARY KEY,name TEXT NOT NULL,name_key TEXT UNIQUE NOT NULL,
 search TEXT NOT NULL,status TEXT NOT NULL,sort TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS employer_accounts (id TEXT PRIMARY KEY, origin TEXT NOT NULL,
 company TEXT NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS model_requests (id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, run_id TEXT NOT NULL, provider TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS model_requests_time ON model_requests(timestamp);
CREATE INDEX IF NOT EXISTS model_requests_run ON model_requests(run_id);
CREATE TABLE IF NOT EXISTS model_request_metadata (request_id INTEGER PRIMARY KEY REFERENCES model_requests(id), model TEXT NOT NULL, effort TEXT NOT NULL, duration REAL NOT NULL, success INTEGER NOT NULL, usage TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS model_limit_override (id INTEGER PRIMARY KEY CHECK(id=1), expires REAL NOT NULL, previous TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS remote_draft_steps (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, tenant TEXT NOT NULL, step TEXT NOT NULL, request_hash TEXT NOT NULL, sources_hash TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL, acknowledgement TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS remote_draft_job ON remote_draft_steps(job_id,created);
CREATE TABLE IF NOT EXISTS draft_operations (id TEXT PRIMARY KEY, job_id TEXT NOT NULL,
 session TEXT NOT NULL, operation TEXT NOT NULL, target TEXT NOT NULL,
 request_commitment TEXT NOT NULL, source_commitment TEXT NOT NULL, state TEXT NOT NULL,
 created TEXT NOT NULL, updated TEXT NOT NULL, acknowledgement TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS confirmed_history (id TEXT PRIMARY KEY, kind TEXT NOT NULL,
 payload TEXT NOT NULL, source TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0,
 revision INTEGER NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workday_drafts (job_id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
 site TEXT NOT NULL, owner_hash TEXT NOT NULL, profile_binding TEXT NOT NULL,
 remote_id TEXT NOT NULL, native_revision TEXT NOT NULL, flow_signature TEXT NOT NULL,
 state TEXT NOT NULL, evidence TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS adapter_verifications (tenant TEXT NOT NULL, signature TEXT NOT NULL, version INTEGER NOT NULL, application_id TEXT NOT NULL, verified TEXT NOT NULL, PRIMARY KEY(tenant,signature,version));
CREATE TABLE IF NOT EXISTS worker_control (id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL);
INSERT OR IGNORE INTO worker_control VALUES(1,0);
CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value TEXT NOT NULL, source TEXT NOT NULL,
 confirmed INTEGER NOT NULL, revision INTEGER NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS templates (id TEXT PRIMARY KEY, category TEXT NOT NULL, body TEXT NOT NULL, revision INTEGER NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS answers (id TEXT PRIMARY KEY, question TEXT NOT NULL, host TEXT NOT NULL,
 options TEXT NOT NULL, value TEXT NOT NULL, fact_key TEXT, revision INTEGER NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS writing_answers (id TEXT PRIMARY KEY, body TEXT NOT NULL, provenance TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS field_bindings (id TEXT PRIMARY KEY, host TEXT NOT NULL, label TEXT NOT NULL,
 options TEXT NOT NULL, fact_key TEXT, template_id TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS verification_challenges (application_id TEXT PRIMARY KEY, provider TEXT NOT NULL,
 url TEXT NOT NULL, company TEXT NOT NULL, requested REAL NOT NULL, code_length INTEGER NOT NULL,
 state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS captcha_handoffs (id TEXT PRIMARY KEY, application_id TEXT NOT NULL UNIQUE,
 run_id TEXT NOT NULL, expires REAL NOT NULL, controller_hash TEXT NOT NULL, heartbeat REAL NOT NULL,
 state TEXT NOT NULL, command TEXT NOT NULL, result TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS report_outbox (id TEXT PRIMARY KEY, recipient TEXT NOT NULL, subject TEXT NOT NULL,
 body TEXT NOT NULL, message_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL, created TEXT NOT NULL,
 attempts INTEGER NOT NULL, provider_id TEXT, sent TEXT, last_error TEXT);
CREATE TABLE IF NOT EXISTS settings_extension (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS voice_preferences (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL, revision INTEGER NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS report_models (id TEXT PRIMARY KEY, model TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS report_dispatch (report_id TEXT PRIMARY KEY, message_id TEXT NOT NULL, started REAL NOT NULL,
 outcome TEXT, checked TEXT);
CREATE TABLE IF NOT EXISTS mail_consumptions (message_id TEXT PRIMARY KEY, challenge_id TEXT NOT NULL,
 consumed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS gmail_api_quota (id INTEGER PRIMARY KEY CHECK(id=1), next_allowed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS recruiting_feedback (id TEXT PRIMARY KEY, owner_hash TEXT NOT NULL,
 message_id TEXT NOT NULL, received TEXT NOT NULL, sender TEXT NOT NULL, subject TEXT NOT NULL,
 excerpt TEXT NOT NULL, category TEXT NOT NULL, candidates TEXT NOT NULL, match_reason TEXT NOT NULL,
 sender_verified INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending', application_id TEXT,
 revision INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, updated TEXT NOT NULL,
 UNIQUE(owner_hash,message_id));
CREATE INDEX IF NOT EXISTS recruiting_feedback_owner_state ON recruiting_feedback(owner_hash,state,received DESC);
CREATE TABLE IF NOT EXISTS recruiting_sync (owner_hash TEXT PRIMARY KEY, watermark REAL NOT NULL,
 query TEXT NOT NULL, pending TEXT NOT NULL, next_page TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prior_application_mail (id TEXT PRIMARY KEY, owner_hash TEXT NOT NULL,
 message_id TEXT NOT NULL, received TEXT NOT NULL, sender TEXT NOT NULL, subject TEXT NOT NULL,
 excerpt TEXT NOT NULL, role_text TEXT NOT NULL, posting_keys TEXT NOT NULL, company_key TEXT NOT NULL,
 category TEXT NOT NULL, sender_verified INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
 job_id TEXT, selected_posting_key TEXT, selected_role_key TEXT,
 revision INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, updated TEXT NOT NULL,
 UNIQUE(owner_hash,message_id));
CREATE INDEX IF NOT EXISTS prior_application_mail_company ON prior_application_mail(owner_hash,company_key,state);
CREATE TABLE IF NOT EXISTS prior_application_mail_companies (mail_id TEXT NOT NULL, company_key TEXT NOT NULL,
 PRIMARY KEY(mail_id,company_key));
CREATE TABLE IF NOT EXISTS prior_application_scans (owner_hash TEXT NOT NULL, company_key TEXT NOT NULL,
 query TEXT NOT NULL, pending TEXT NOT NULL, next_page TEXT NOT NULL, started REAL NOT NULL,
 completed REAL, updated TEXT NOT NULL, PRIMARY KEY(owner_hash,company_key));
CREATE TABLE IF NOT EXISTS prior_scan_protocols (owner_hash TEXT NOT NULL, company_key TEXT NOT NULL,
 protocol TEXT NOT NULL, PRIMARY KEY(owner_hash,company_key));
CREATE TABLE IF NOT EXISTS prior_application_company_names (company_key TEXT NOT NULL,
 email_company_key TEXT NOT NULL, name TEXT NOT NULL, source TEXT NOT NULL, checked TEXT NOT NULL,
 PRIMARY KEY(company_key,email_company_key));
CREATE TABLE IF NOT EXISTS materials (id TEXT PRIMARY KEY, hash TEXT NOT NULL, filename TEXT NOT NULL,
 original_name TEXT NOT NULL, media_type TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
 confirmed INTEGER NOT NULL, role TEXT NOT NULL, revision INTEGER NOT NULL, created TEXT NOT NULL,
 updated TEXT NOT NULL, UNIQUE(hash,kind));
CREATE TABLE IF NOT EXISTS documents (kind TEXT PRIMARY KEY, hash TEXT NOT NULL, filename TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS generated_documents (job_id TEXT NOT NULL, kind TEXT NOT NULL,
 hash TEXT NOT NULL, filename TEXT NOT NULL, fingerprint TEXT NOT NULL, provenance TEXT NOT NULL,
 created TEXT NOT NULL, PRIMARY KEY(job_id,kind));
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, company TEXT NOT NULL, company_key TEXT NOT NULL,
 title TEXT NOT NULL, url TEXT UNIQUE NOT NULL, host TEXT NOT NULL, source TEXT NOT NULL,
 payload TEXT NOT NULL, score INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'discovered',
 reason TEXT NOT NULL DEFAULT '', first_seen TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS job_decisions (job_id TEXT PRIMARY KEY, decision TEXT NOT NULL,
 previous_status TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE,
 company_key TEXT NOT NULL, state TEXT NOT NULL, package TEXT NOT NULL, hash TEXT NOT NULL,
 created TEXT NOT NULL, updated TEXT NOT NULL, attempted TEXT, confirmation TEXT, screenshot TEXT);
CREATE TABLE IF NOT EXISTS archived_applications (id TEXT PRIMARY KEY, job_id TEXT NOT NULL,
 company_key TEXT NOT NULL, state TEXT NOT NULL, package TEXT NOT NULL, hash TEXT NOT NULL,
 created TEXT NOT NULL, updated TEXT NOT NULL, attempted TEXT, confirmation TEXT, screenshot TEXT,
 origin TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS archived_applications_job ON archived_applications(job_id);
CREATE TABLE IF NOT EXISTS retry_authorizations (previous_id TEXT PRIMARY KEY, job_id TEXT NOT NULL,
 package_hash TEXT NOT NULL, source_revision TEXT NOT NULL, state TEXT NOT NULL,
 owner TEXT NOT NULL DEFAULT '', application_id TEXT NOT NULL DEFAULT '');
CREATE VIEW IF NOT EXISTS application_records AS
 SELECT id,job_id,company_key,state,package,hash,created,updated,attempted,confirmation,screenshot FROM applications
 UNION ALL
 SELECT id,job_id,company_key,state,package,hash,created,updated,attempted,confirmation,screenshot FROM archived_applications;
CREATE TABLE IF NOT EXISTS questions (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, host TEXT NOT NULL,
 label TEXT NOT NULL, options TEXT NOT NULL, reason TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
 kind TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sources (id TEXT PRIMARY KEY, status TEXT NOT NULL, checked TEXT NOT NULL,
 error TEXT NOT NULL DEFAULT '', payload TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, started TEXT NOT NULL, finished TEXT,
 status TEXT NOT NULL, submitted INTEGER NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS platform_connections (id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
 discovery_enabled INTEGER NOT NULL DEFAULT 0, native_apply_enabled INTEGER NOT NULL DEFAULT 0,
 checked TEXT, session_state TEXT NOT NULL DEFAULT 'not_connected', detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS connection_flows (connection_id TEXT NOT NULL, capability TEXT NOT NULL,
 version INTEGER NOT NULL, signature TEXT NOT NULL, evidence TEXT NOT NULL, verified TEXT NOT NULL,
 PRIMARY KEY(connection_id,capability,version,signature));
CREATE TABLE IF NOT EXISTS job_origins (connection_id TEXT NOT NULL, platform_job_id TEXT NOT NULL,
 job_id TEXT NOT NULL, listing_url TEXT NOT NULL, observed TEXT NOT NULL,
 PRIMARY KEY(connection_id,platform_job_id));
CREATE INDEX IF NOT EXISTS job_origins_job ON job_origins(job_id);
CREATE TABLE IF NOT EXISTS connection_conflicts (connection_id TEXT NOT NULL, platform_job_id TEXT NOT NULL,
 job_id TEXT NOT NULL, candidate TEXT NOT NULL, detail TEXT NOT NULL, observed TEXT NOT NULL,
 PRIMARY KEY(connection_id,platform_job_id));
CREATE INDEX IF NOT EXISTS connection_conflicts_job ON connection_conflicts(job_id);
CREATE TABLE IF NOT EXISTS application_artifacts (id TEXT PRIMARY KEY, job_id TEXT NOT NULL,
 requirement_key TEXT NOT NULL, kind TEXT NOT NULL, revision INTEGER NOT NULL, hash TEXT NOT NULL,
 filename TEXT NOT NULL, content TEXT NOT NULL, provenance TEXT NOT NULL, fingerprint TEXT NOT NULL,
 created TEXT NOT NULL, UNIQUE(job_id,requirement_key,revision));
CREATE INDEX IF NOT EXISTS application_artifacts_job ON application_artifacts(job_id,created DESC);
CREATE TABLE IF NOT EXISTS platform_documents (connection_id TEXT NOT NULL, hash TEXT NOT NULL,
 kind TEXT NOT NULL, remote_id TEXT NOT NULL, acknowledged TEXT NOT NULL,
 PRIMARY KEY(connection_id,hash,kind));
CREATE TABLE IF NOT EXISTS connection_receipts (application_id TEXT PRIMARY KEY, connection_id TEXT NOT NULL,
 receipt TEXT NOT NULL, request_hash TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS saved_view_connections (view_id TEXT PRIMARY KEY, source TEXT NOT NULL,
 destination TEXT NOT NULL, min_fit INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS applications_company_state ON applications(company_key,state);
CREATE INDEX IF NOT EXISTS applications_state_attempted ON applications(state,attempted);
CREATE INDEX IF NOT EXISTS draft_operations_state_operation ON draft_operations(state,operation,job_id);
CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(first_seen DESC,id);
CREATE INDEX IF NOT EXISTS jobs_fit ON jobs(score DESC,first_seen DESC,id);
CREATE INDEX IF NOT EXISTS jobs_dashboard_rank ON jobs(status,reason,score DESC,first_seen DESC,id);
CREATE INDEX IF NOT EXISTS questions_unresolved_job ON questions(resolved,job_id);
CREATE INDEX IF NOT EXISTS events_kind_subject_seq ON events(kind,subject,seq DESC);
CREATE INDEX IF NOT EXISTS events_kind_timestamp ON events(kind,timestamp);
CREATE INDEX IF NOT EXISTS job_holds_reason_job ON job_holds(reason,job_id);
CREATE INDEX IF NOT EXISTS employer_accounts_state ON employer_accounts(state);
CREATE INDEX IF NOT EXISTS runs_status_started ON runs(status,started);
"""

# Settings added after 0.5.0rc16. That release rejects unknown keys in the
# shared settings record, so these live in their own row: a ledger written by
# this code stays readable by the previous release after a code rollback.
EXTENSION_KEYS = ('allowed_application_ats', 'uncertain_application_scope', 'rollout_stage', 'stop_on_uncertain_outcome', 'resume_style', 'uncertain_stop_scope')


def config_json(settings):
    """The shared settings record, limited to keys the previous release accepts."""
    return json.dumps({key: value for key, value in settings.items() if key not in EXTENSION_KEYS})


def write_settings(db, settings):
    db.execute('UPDATE config SET value=? WHERE id=1', (config_json(settings),))
    extensions={key:settings[key] for key in EXTENSION_KEYS if key in settings}
    # The default (posting) is omitted: a rolled-back release that predates it
    # then reads its own stricter default instead of rejecting an unknown value.
    if extensions.get('uncertain_stop_scope')=='posting':extensions.pop('uncertain_stop_scope')
    db.execute('INSERT OR REPLACE INTO settings_extension VALUES(1,?,?)',
               (json.dumps(extensions), now()))


APPLICATION_METADATA = 'id,job_id,company_key,state,hash,created,updated,attempted,confirmation,screenshot'
APPLICATION_COLUMNS = 'id,job_id,company_key,state,package,hash,created,updated,attempted,confirmation,screenshot'


class Store:
    def __init__(self, root: Path):
        self.root = private_dir(root)
        self.path = self.root / "ledger.sqlite3"
        if self.path.is_symlink():
            raise ValueError("Ledger must not be a symlink")
        self.db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        try:
            try:metadata=self.db.execute('SELECT fingerprint,schema_version FROM schema_metadata WHERE id=1').fetchone()
            except sqlite3.OperationalError as error:
                if not any(message in str(error) for message in ('no such table: schema_metadata','no such column: schema_version')):raise
                metadata=None
            fingerprint=digest(SCHEMA)
            if (not metadata or metadata['fingerprint']!=fingerprint
                    or metadata['schema_version']!=self.db.execute('PRAGMA schema_version').fetchone()[0]):
                # Schema, seed config and readiness must commit together. Start
                # inside executescript: it commits a transaction opened before
                # the call. One FULL-sync commit also avoids syncing every DDL
                # statement separately on slower disks. Closing on failure
                # rolls back the whole initialization, including schema changes.
                self.db.executescript('BEGIN IMMEDIATE;\n'+SCHEMA)
                if 'schema_version' not in {row['name'] for row in self.db.execute('PRAGMA table_info(schema_metadata)')}:
                    self.db.execute('ALTER TABLE schema_metadata ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 0')
                self.db.execute("INSERT OR IGNORE INTO config VALUES (1, ?)", (config_json(DEFAULTS),))
                self.db.execute('INSERT OR REPLACE INTO schema_metadata(id,fingerprint,schema_version) VALUES(1,?,?)',
                                (fingerprint,self.db.execute('PRAGMA schema_version').fetchone()[0]))
                self.db.execute('COMMIT')
            elif not self.db.execute('SELECT 1 FROM config WHERE id=1').fetchone():
                self.db.execute('INSERT OR IGNORE INTO config VALUES(1,?)',(config_json(DEFAULTS),))
            os.chmod(self.path, 0o600)
        except BaseException:
            self.db.close();raise

    def close(self):
        self.db.close()

    def history_entries(self, kind=None, confirmed_only=True):
        from .workday_history import entries
        return entries(self, kind, confirmed_only)

    def put_history_entry(self, kind, values, *, source, confirmed=False, entry_id=None):
        from .workday_history import put
        return put(self, kind, values, source=source, confirmed=confirmed, entry_id=entry_id)

    def withdraw_history_entry(self, entry_id):
        from .workday_history import withdraw
        return withdraw(self, entry_id)

    @contextlib.contextmanager
    def transaction(self):
        nested=self.db.in_transaction
        savepoint='hireme_'+uuid.uuid4().hex if nested else None
        self.db.execute('SAVEPOINT '+savepoint if nested else 'BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('RELEASE SAVEPOINT '+savepoint if nested else 'COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK TO SAVEPOINT '+savepoint if nested else 'ROLLBACK')
            if nested:self.db.execute('RELEASE SAVEPOINT '+savepoint)
            raise

    def settings(self):
        override=self.db.execute('SELECT expires,previous FROM model_limit_override WHERE id=1').fetchone()
        if override and time.time()>=override['expires']:
            with self.transaction():
                override=self.db.execute('SELECT expires,previous FROM model_limit_override WHERE id=1').fetchone()
                if override and time.time()>=override['expires']:
                    saved=json.loads(self.db.execute('SELECT value FROM config').fetchone()[0])
                    saved.update(json.loads(override['previous']))
                    self.db.execute('UPDATE config SET value=? WHERE id=1',(json.dumps(saved),))
                    self.db.execute('DELETE FROM model_limit_override WHERE id=1')
                    self.event('model_limits_restored','config',json.loads(override['previous']))
        # Newer keys live in their own row; one still present in the shared
        # record (written before this layout) is used until the next save.
        return read_settings(self.db)

    def temporary_model_limits(self,daily=500,cycle=200,seconds=21600):
        if type(seconds) is not int or not 1<=seconds<=86400:raise ValueError('Temporary limits require an expiry within 24 hours')
        with self.transaction():
            saved=self.settings()
            if self.db.execute('SELECT 1 FROM model_limit_override').fetchone():raise ValueError('Restore the active temporary limit first')
            previous={k:saved[k] for k in ('max_model_requests_per_day','max_model_requests_per_cycle')}
            updated=validate_settings({'max_model_requests_per_day':daily,'max_model_requests_per_cycle':cycle},saved)
            self.db.execute('INSERT INTO model_limit_override VALUES(1,?,?)',(time.time()+seconds,json.dumps(previous)))
            write_settings(self.db,updated)
            self.event('model_limits_temporarily_raised','config',{'daily':daily,'cycle':cycle,'expires_in':seconds})

    def restore_model_limits(self):
        self.db.execute('UPDATE model_limit_override SET expires=0 WHERE id=1')
        return self.settings()

    def control_generation(self):
        return self.db.execute('SELECT generation FROM worker_control WHERE id=1').fetchone()[0]

    def checkpoint(self):
        preparation_generation=getattr(self,'preparation_generation',None)
        if preparation_generation is not None and preparation_generation!=self.control_generation():
            raise Blocked('paused')
        discovery_generation=getattr(self,'discovery_generation',None)
        if discovery_generation is not None and discovery_generation!=self.control_generation():
            raise Blocked('paused')
        generation=getattr(self,'run_generation',None)
        if generation is not None and (generation!=self.control_generation() or not self.settings()['live_enabled']):
            raise Blocked('paused')
        deadline=getattr(self,'run_deadline',None)
        if deadline is not None and time.monotonic()>=deadline:
            raise Blocked('cycle_timeout','The batch time budget was reached')

    def reserve_model_request(self):
        if self.db.in_transaction:raise Blocked('model_request_transaction','Reserve model requests outside applicant-data transactions')
        with self.transaction():
            self.checkpoint()
            s=self.settings();rid=getattr(self,'active_run_id',None) or 'setup:'+datetime.now(ZoneInfo(s['timezone'])).date().isoformat()
            today=datetime.now(ZoneInfo(s['timezone'])).date()
            daily=sum(datetime.fromisoformat(r[0]).astimezone(ZoneInfo(s['timezone'])).date()==today for r in self.db.execute('SELECT timestamp FROM model_requests WHERE timestamp>=?',((datetime.now(timezone.utc)-timedelta(days=2)).isoformat(),)))
            cycle=self.db.execute('SELECT count(*) FROM model_requests WHERE run_id=?',(rid,)).fetchone()[0]
            if daily>=s['max_model_requests_per_day'] or cycle>=s['max_model_requests_per_cycle']:raise Blocked('model_budget_exhausted','Wait for the next batch/day or change your request limits')
            self.db.execute('INSERT INTO model_requests(timestamp,run_id,provider) VALUES(?,?,?)',(now(),rid,s['provider']))
            return self.db.execute('SELECT last_insert_rowid()').fetchone()[0]

    def event(self, kind, subject, detail):
        self.db.execute("INSERT INTO events(timestamp,kind,subject,detail) VALUES(?,?,?,?)",
                        (now(), kind, str(subject), json.dumps(detail, ensure_ascii=False)))

    def update_settings(self, changes):
        with self.transaction():
            s = validate_settings(changes, self.settings())
            if s["live_enabled"] and (not s["onboarding_complete"] or self.missing_setup()):
                raise ValueError("Finish confirmed onboarding before enabling submissions")
            if changes.get("live_enabled") is False:
                self.db.execute("UPDATE worker_control SET generation=generation+1 WHERE id=1")
                self.event("pause_requested", "worker", {})
            write_settings(self.db,s)
            self.event("settings_updated", "config", changes)
        self.export_config()
        return s

    def facts(self, confirmed=True):
        rows = self.db.execute("SELECT * FROM facts" + (" WHERE confirmed=1" if confirmed else ""))
        return {r["key"]: dict(r) for r in rows}

    def put_facts(self, values, source="user", confirmed=True, clear_keys=None):
        # A dashboard submission is an explicit user confirmation, not model approval.
        if not isinstance(values, dict):
            raise ValueError("Provide a facts object")
        clear_keys = [] if clear_keys is None else clear_keys
        if not isinstance(clear_keys, list) or any(
                not isinstance(key, str) or key not in FACTS for key in clear_keys):
            raise ValueError("Choose known facts to clear")
        cleared = set(clear_keys)
        values = {key: validate_fact(key, value) for key, value in values.items()
                  if value is not None and value != ""}
        if cleared & values.keys():
            raise ValueError("A fact cannot be saved and cleared at the same time")
        with self.transaction():
            old = self.facts(False)
            history = bool(self.db.execute("SELECT 1 FROM application_records LIMIT 1").fetchone()
                           or self.db.execute("SELECT 1 FROM employer_accounts LIMIT 1").fetchone())
            if old.get("email", {}).get("confirmed") and history:
                if "email" in cleared:
                    raise ValueError("Applicant identity cannot be cleared after application or account history exists")
                if "email" in values and values["email"] != old["email"]["value"]:
                    raise ValueError("Applicant identity cannot change after application or account history exists")
            for key, value in values.items():
                self.db.execute("""INSERT INTO facts VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,source=excluded.source,confirmed=excluded.confirmed,
                    revision=facts.revision+1,updated=excluded.updated""",
                    (key, value, source, int(confirmed), 1, now()))
            for key in cleared:
                # Preserve revisions so revoked facts cannot be mistaken for old confirmations.
                self.db.execute("""UPDATE facts SET value='',source='revoked',confirmed=0,
                    revision=revision+1,updated=? WHERE key=?""", (now(), key))
            if cleared:
                self.event("facts_revoked", "profile", sorted(cleared))
                if cleared & REQUIRED and self.settings()['live_enabled']:
                    settings = self.settings()
                    settings['live_enabled'] = False
                    write_settings(self.db,settings)
                    self.db.execute("UPDATE worker_control SET generation=generation+1 WHERE id=1")
                    self.event("pause_requested", "worker", {'reason': 'required_fact_removed'})
            self.event("facts_confirmed" if confirmed else "facts_proposed", "profile", sorted(values))
            self.discard_prepared()
        if not self.db.in_transaction:self.export_config()

    def export_config(self):
        atomic_json(self.root / "config" / "profile.json", {k:v["value"] for k,v in self.facts().items()})
        atomic_json(self.root / "config" / "settings.json", self.settings())
        atomic_json(self.root / "config" / "answers.json", [dict(x) for x in self.db.execute("SELECT * FROM answers")])

    def discard_prepared(self,job_ids=None):
        """Caller owns a transaction. Reset only jobs whose unattempted draft is removed."""
        def group(ids=None):
            clause="state='prepared'";parameters=[]
            if ids is not None:
                clause+=' AND job_id IN ('+','.join('?' for _ in ids)+')';parameters.extend(ids)
            self.db.execute("UPDATE jobs SET status='discovered',reason='',updated=? WHERE status='prepared' AND id IN (SELECT job_id FROM applications WHERE "+clause+')',(now(),*parameters))
            return self.db.execute('DELETE FROM applications WHERE '+clause,parameters).rowcount
        if job_ids is None:return group()
        identifiers=iter(job_ids);count=0
        size=min(500,max(1,self.db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)-1))
        while batch:=list(islice(identifiers,size)):count+=group(batch)
        return count

    def missing_setup(self):
        missing = sorted(REQUIRED - self.facts().keys())
        if not self.document_available('resume'):
            missing.append("resume")
        f = self.facts()
        if all(k in f for k in ("earliest_start", "latest_start")) and f["earliest_start"]["value"] > f["latest_start"]["value"]:
            missing.append("valid start window")
        if self.db.execute("SELECT 1 FROM questions WHERE reason='legacy_history_review' AND resolved=0").fetchone():
            missing.append("legacy history review")
        return missing

    def document_available(self,kind):
        row=self.db.execute('SELECT hash,filename FROM documents WHERE kind=?',(kind,)).fetchone()
        if not row or not isinstance(row['hash'],str) or not isinstance(row['filename'],str) or not re.fullmatch(r'[a-f0-9]{64}',row['hash']) or row['filename']!=row['hash']+'.pdf':return False
        parent=self.root/'documents';path=parent/row['filename']
        try:
            if parent.is_symlink() or path.is_symlink() or not path.is_file():return False
            # Availability only: full document hashing still happens before upload.
            with path.open('rb') as document:return document.read(5)==b'%PDF-'
        except OSError:return False

    @staticmethod
    def question_key(host, label, options):
        return digest([host.lower(), " ".join(label.casefold().split()), options])

    def ask(self, job_id, host, label, options, reason="missing_fact", *, field=None, context=None):
        if field is not None:
            from .field_context import field_context
            metadata=field_context(host,field,context)
            key=digest(['approved_answer',metadata])
            self.db.execute('INSERT OR REPLACE INTO question_contexts VALUES(?,?)',(key,json.dumps(metadata)))
        else:key = self.question_key(host, label, options)
        self.db.execute("INSERT INTO questions VALUES(?,?,?,?,?,?,0) ON CONFLICT(id) DO UPDATE SET job_id=excluded.job_id,reason=excluded.reason,resolved=0",
                        (key, job_id, host, label, json.dumps(options), reason))
        return key

    def retire_questions(self, job_id, keep):
        """Hide a job's unanswered questions that its latest attempt did not ask again."""
        keep=sorted(keep)
        self.db.execute('UPDATE questions SET resolved=1 WHERE job_id=? AND resolved=0 AND reason!=?'
                        +(' AND id NOT IN ('+','.join('?' for _ in keep)+')' if keep else ''),(job_id,'legacy_history_review',*keep))

    def answer_question(self, qid, value, fact_key=None):
        q = self.db.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()
        if not q:
            raise ValueError("Question does not exist")
        if not isinstance(value,str) or not value.strip() or len(value)>12000:
            raise ValueError("A nonempty answer is required")
        options = json.loads(q["options"])
        if options:
            metadata=self.db.execute('SELECT context FROM question_contexts WHERE id=?',(qid,)).fetchone()
            context=json.loads(metadata['context']) if metadata else {}
            from .answers import _listed_answer
            field={'label':q['label'],'type':context.get('widget'),'options':options}
            if not _listed_answer(field,value):
                raise ValueError("Choose the exact listed options and the number requested by this question")
        if fact_key:
            f = self.facts().get(fact_key)
            if not f or f["value"] != value:
                raise ValueError("Answer must equal the confirmed fact")
        with self.transaction():
            self.db.execute("""INSERT INTO answers VALUES(?,?,?,?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET
                value=excluded.value,fact_key=excluded.fact_key,revision=answers.revision+1,updated=excluded.updated""",
                (qid,q["label"],q["host"],q["options"],value,fact_key,now()))
            self.db.execute("UPDATE questions SET resolved=1 WHERE id=?", (qid,))
            self.db.execute("""UPDATE jobs SET status='discovered',reason='',updated=? WHERE status='blocked' AND id IN
                (SELECT job_id FROM questions WHERE id=?)""", (now(),qid))
            self.event("answer_saved",qid,{"fact_key":fact_key})
        self.export_config()

    def put_template(self, category, body, tid=None):
        if category not in ("motivation", "project", "experience") or not isinstance(body,str) or not 20<=len(body)<=12000:
            raise ValueError("Choose a template category and 20–12000 characters of confirmed text")
        tid=tid or uuid.uuid4().hex
        self.db.execute("INSERT INTO templates VALUES(?,?,?,1,?) ON CONFLICT(id) DO UPDATE SET category=excluded.category,body=excluded.body,revision=templates.revision+1,updated=excluded.updated",(tid,category,body,now()))
        self.event("template_confirmed",tid,{"category":category})
        return tid

    def _user_template(self, tid):
        if not isinstance(tid, str) or not tid or len(tid) > 100:
            raise ValueError("Choose an existing approved wording")
        if tid.startswith('material:'):
            raise ValueError("Edit or revoke this source in Writing & context")
        row = self.db.execute('SELECT * FROM templates WHERE id=?', (tid,)).fetchone()
        if not row:
            raise ValueError("Approved wording not found")
        return row

    def edit_template(self, tid, category, body):
        with self.transaction():
            self._user_template(tid)
            self.put_template(category, body, tid)
            self.discard_prepared()
        return tid

    def revoke_template(self, tid):
        with self.transaction():
            row = self._user_template(tid)
            self.db.execute('DELETE FROM templates WHERE id=?', (tid,))
            self.discard_prepared()
            self.event('template_revoked', tid, {'category': row['category']})

    def templates(self):
        return [dict(x) for x in self.db.execute("SELECT * FROM templates")]

    def saved_answer(self, host, label, options, *, field=None, context=None):
        if field is not None:
            from .field_context import field_context, approval_context, requires_application_approval, MAPPING_VERSION
            current=field_context(host,field,context)
            if requires_application_approval(field) and not current.get('application_agreement_job'):return None
            scoped=digest(['approved_answer',current])
            r=self.db.execute('SELECT * FROM answers WHERE id=?',(scoped,)).fetchone()
            if r:return dict(r)
            comparison=digest(approval_context(current))
            source_scope={key:value for key,value in approval_context(current).items() if key!='options'}
            source_matches=[]
            for candidate in self.db.execute('SELECT a.*,q.context FROM answers a JOIN question_contexts q ON q.id=a.id WHERE a.host=? ORDER BY a.updated DESC,a.id',(host,)):
                try:previous=json.loads(candidate['context'])
                except (ValueError,TypeError):continue
                if isinstance(previous,dict) and previous.get('version') in range(3,MAPPING_VERSION+1) and digest(approval_context(previous))==comparison:
                    # Rule updates invalidate model bindings, not an unchanged
                    # explicit user approval. Resolve still validates its value.
                    result=dict(candidate);result.pop('context');return result
                if not current.get('workday_source_job') or not isinstance(previous,dict) or candidate['fact_key']:continue
                prior=approval_context(previous)
                if {key:value for key,value in prior.items() if key!='options'}!=source_scope:continue
                # Native Workday prompt searches render different windows of
                # the same menu. Reuse the exact approved leaf in this job and
                # group only after it reappears with the same native value.
                value=candidate['value']
                matches=[list(pair) for pair in current['options'] if pair[0]==value]
                if len(matches)==1 and [pair for pair in previous.get('options',[]) if pair[0]==value]==matches:
                    result=dict(candidate);result.pop('context');source_matches.append(result)
            if source_matches:
                if len({row['value'] for row in source_matches})==1:return source_matches[0]
                return None
            if requires_application_approval(field):return None
        qid = self.question_key(host,label,options)
        r = self.db.execute("SELECT * FROM answers WHERE id=?",(qid,)).fetchone()
        if not r and '|' in host:
            # User-linked universal facts can be reused for identical wording/options at the same ATS.
            universal={'full_name','first_name','last_name','email','phone','location','street','city','state','postal_code','country','linkedin','github','website','school','high_school','major','graduation','gpa','work_authorized_us','needs_sponsorship','citizenship','us_person','unrestricted_authorization','race','gender','veteran','disability','professional_years'}
            for candidate in self.db.execute("SELECT * FROM answers WHERE question=? AND options=? AND fact_key IS NOT NULL",(label,json.dumps(options))):
                if candidate['host'].split('|',1)[0]==host.split('|',1)[0] and candidate['fact_key'] in universal:
                    r=candidate;break
        return dict(r) if r else None

    def writing_answer(self, host, label, options):
        row=self.db.execute('SELECT * FROM writing_answers WHERE id=?',(self.question_key(host,label,options),)).fetchone()
        return {'value':row['body'],'provenance':json.loads(row['provenance'])} if row else None

    def save_writing_answer(self, host, label, options, answer):
        self.db.execute('INSERT OR REPLACE INTO writing_answers VALUES(?,?,?)',
                        (self.question_key(host,label,options),answer['value'],json.dumps(answer['provenance'])))

    def field_binding(self, host, label, options):
        row=self.db.execute('SELECT * FROM field_bindings WHERE id=?',(self.question_key(host,label,options),)).fetchone()
        return dict(row) if row else None

    def bind_field(self, host, label, options, fact_key=None, template_id=None):
        if bool(fact_key)==bool(template_id):raise ValueError('Choose one supported source')
        if fact_key and fact_key not in self.facts():raise ValueError('Unconfirmed fact')
        if template_id and not any(t['id']==template_id for t in self.templates()):raise ValueError('Unknown template')
        self.db.execute('INSERT OR REPLACE INTO field_bindings VALUES(?,?,?,?,?,?,?)',
                        (self.question_key(host,label,options),host,label,json.dumps(options),fact_key,template_id,now()))

    def resolve_known_question(self, host, label, options=None, *, field=None, context=None):
        if field is not None:
            from .field_context import field_context, approval_context, MAPPING_VERSION
            metadata=field_context(host,field,context)
            identifiers=[digest(['approved_answer',metadata])]
            comparison=digest(approval_context(metadata))
            for row in self.db.execute('SELECT q.id,q.job_id,q.label,c.context FROM questions q LEFT JOIN question_contexts c ON c.id=q.id WHERE (q.host=? OR q.job_id=?) AND q.resolved=0',(host,(context or {}).get('id'))):
                if row['context'] is None:
                    legacy_label=' '.join(row['label'].casefold().split()).rstrip(' *?:')
                    # These unique profile controls had dynamic option lists in
                    # old forms. Retire their obsolete queue entries only after
                    # the current control resolves; never import an approval.
                    if (row['job_id']==(context or {}).get('id') and legacy_label==metadata['label']
                            and legacy_label in {'school','degree'} and not metadata.get('section_entry',0)):
                        identifiers.append(row['id'])
                    continue
                try:previous=json.loads(row['context'])
                except (ValueError,TypeError):continue
                same_field=(isinstance(previous,dict) and row['job_id']==(context or {}).get('id')
                            and previous.get('label')==metadata['label']
                            and previous.get('section','')==metadata['section']
                            and previous.get('section_entry',0)==metadata.get('section_entry',0))
                corrected_sms=(isinstance(previous,dict) and row['job_id']==(context or {}).get('id')
                               and metadata['label']=='consent to receiving text messages' and previous.get('label')=='phone'
                               and previous.get('widget')==metadata['widget']=='radio'
                               and previous.get('options')==[list(pair) for pair in metadata['options']])
                if isinstance(previous,dict) and previous.get('version') in range(3,MAPPING_VERSION+1) and (same_field or corrected_sms or digest(approval_context(previous))==comparison):
                    # A successfully resolved current field retires its obsolete
                    # question for this job. Saved approvals retain strict scope.
                    identifiers.append(row['id'])
            # Unscoped historical dates cannot establish which section was reviewed.
            if not field.get('section'):identifiers.append(self.question_key(host,label,options or []))
            self.db.execute('UPDATE questions SET resolved=1 WHERE id IN ('+','.join('?' for _ in identifiers)+') AND reason!=?',(*identifiers,'legacy_history_review'))
        else:
            self.db.execute('UPDATE questions SET resolved=1 WHERE host=? AND label=? AND reason!=?',(host,label,'legacy_history_review'))


    def upsert_job(self, job):
        # A requisition URL owns its durable identity, even if an imported record
        # supplies another ID. Refresh display metadata alongside its payload;
        # recorded application keys and outcome states remain evidence.
        with self.transaction():
            existing=self.db.execute('SELECT id,payload FROM jobs WHERE url=?',(job['url'],)).fetchone()
            key=existing['id'] if existing else job['id']
            previous=json.loads(existing['payload']) if existing else None
            from .posting_inspection import needs_details
            if previous and not (job.get('_employer_posting_read') or job.get('answer_scope')) and needs_details(job):
                # The discovery source can remain an aggregator after an exact
                # employer read. A sparse rediscovery cannot replace that read.
                verified=previous.get('_employer_posting_read') or previous.get('answer_scope')
                native=previous.get('source','').startswith(('gh:','ash:','lv:'))
                index=job.get('source','').startswith(('simplify:','tech-internships:'))
                if (verified or native and index) and not needs_details(previous):
                    job=previous
            payload={**job,'id':key}
            material_fields=('title','location','description','employment_type','employment_countries')
            refreshed=(previous is not None and job.get('_employer_posting_read') and
                       any(job.get(k)!=previous.get(k) for k in material_fields))
            if refreshed and job['host']=='jobs.ashbyhq.com':
                # Only clear a local, unattempted package. An existing remote
                # operation or retry reservation must keep its original evidence.
                protected=self.db.execute('''SELECT 1 FROM draft_operations WHERE job_id=?
                    UNION ALL SELECT 1 FROM remote_draft_steps WHERE job_id=?
                    UNION ALL SELECT 1 FROM retry_authorizations WHERE job_id=? LIMIT 1''',(key,key,key)).fetchone()
                if not protected and self.discard_prepared([key]):
                    self.event('prepared_posting_changed',key,{})
            if job.get('answer_scope') and existing and not refreshed:
                payload['_listing_hash']=previous.get('_listing_hash') or digest({k:previous.get(k,'') for k in ('url','company','title','location','description')})
            else:
                payload['_listing_hash']=digest({k:job.get(k,'') for k in ('url','company','title','location','description')})
            if (previous and job.get('source','').startswith('gh:') and not job.get('_greenhouse_form_pay_checked')
                    and previous.get('_greenhouse_form_pay_checked')
                    and previous.get('_listing_hash')==payload['_listing_hash']):
                # The board list does not include questions. Carry the evidence
                # only across a refresh of the same unchanged posting.
                payload['_greenhouse_form_pay_checked']=previous['_greenhouse_form_pay_checked']
                payload['_greenhouse_form_hourly_rate']=previous.get('_greenhouse_form_hourly_rate')
            ck=self.company(job['company'])
            self.db.execute("""INSERT INTO jobs(id,company,company_key,title,url,host,source,payload,first_seen,updated)
             VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
             company=excluded.company,company_key=excluded.company_key,title=excluded.title,
             host=excluded.host,source=excluded.source,payload=excluded.payload,updated=excluded.updated""",
              (key,job['company'],ck,job['title'],job['url'],job['host'],job['source'],json.dumps(payload),now(),now()))
        return key

    def company(self, name, settings=None):
        s=self.settings() if settings is None else settings
        return company_normalizer(s['company_aliases'])(name)

    def decide_job(self, jid, decision):
        if decision not in ('manually_applied','skipped','undo'):
            raise ValueError('Choose applied manually, do not apply, or undo')
        with self.transaction():
            job=self.db.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
            if not job:raise ValueError('Job not found')
            app=self.db.execute("SELECT 1 FROM application_records WHERE job_id=? AND state IN ('submitting','unknown','awaiting_verification','confirmed')",(jid,)).fetchone()
            if app:
                raise ValueError('This application already has a submission record; reconcile uncertain outcomes first')
            previous=self.db.execute('SELECT * FROM job_decisions WHERE job_id=?',(jid,)).fetchone()
            if decision=='undo':
                if not previous:raise ValueError('No manual decision to undo')
                self.db.execute('DELETE FROM job_decisions WHERE job_id=?',(jid,))
                self.db.execute("UPDATE jobs SET status='discovered',reason='',updated=? WHERE id=?",(now(),jid))
            else:
                self.db.execute("INSERT INTO job_decisions VALUES(?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET decision=excluded.decision,created=excluded.created",
                    (jid,decision,job['status'],now()))
                self.db.execute("UPDATE jobs SET status=?,reason='',updated=? WHERE id=?",(decision,now(),jid))
            self.event('job_decision',jid,{'decision':decision})

    def check_job_decision(self, jid):
        decision=self.db.execute('SELECT decision FROM job_decisions WHERE job_id=?',(jid,)).fetchone()
        if decision:raise Blocked(decision[0])

    def block(self, jid, reason, detail=""):
        text=reason + (": " + detail if detail else "")
        changed=self.db.execute("UPDATE jobs SET status='blocked',reason=?,updated=? WHERE id=? AND id NOT IN (SELECT job_id FROM job_decisions) AND NOT (status='blocked' AND reason IS ?)",(text,now(),jid,text)).rowcount
        unchanged=not changed and self.db.execute("SELECT 1 FROM jobs WHERE id=? AND status='blocked' AND reason IS ?",(jid,text)).fetchone()
        if not unchanged:self.event("blocked",jid,{"reason":reason,"detail":detail})

    def application_history(self, settings=None, states=None):
        """Narrow history rows with current and originally recorded company identities.

        Alias edits must not hide prior attempts. Stored keys remain evidence; current
        aliases and the employer name on the original posting supplement those keys.
        """
        settings = self.settings() if settings is None else settings
        normalize = company_normalizer(settings['company_aliases'])
        where = '' if states is None else ' WHERE a.state IN (' + ','.join('?' for _ in states) + ')'
        rows = self.db.execute('''SELECT a.id,a.job_id,a.company_key,a.state,a.created,a.attempted,j.company,j.title,
            json_extract(j.payload,'$.location') AS location
            FROM application_records a LEFT JOIN jobs j ON j.id=a.job_id''' + where, () if states is None else states)
        history = []
        for row in rows:
            entry = dict(row)
            keys = {row['company_key'], normalize(row['company_key'])}
            if row['company']: keys.add(normalize(row['company']))
            entry['company_keys'] = keys
            history.append(entry)
        return history

    def _check_budget(self, job, s, *, application_id=None):
        self.check_job_decision(job["id"])
        from .application_evidence import ats_for
        if s['allowed_application_ats'] and ats_for(job['url']) not in s['allowed_application_ats']:
            raise Blocked('ats_out_of_scope','This ATS is outside the enabled application scope')
        if s['uncertain_application_scope']=='posting':
            prior=self.db.execute("SELECT id FROM applications WHERE job_id=? AND state!='prepared'",(job['id'],)).fetchone()
            if prior and prior['id']!=application_id:
                raise Blocked('duplicate_or_uncertain','This posting already has a retained application attempt')
        from .browser_agent_protocol import guard_pending
        guard_pending(self,job)
        from .prior_applications import check_saved
        check_saved(self,job)
        from .retry_authorization import permits
        for previous in self.db.execute("SELECT id,job_id,state FROM archived_applications WHERE job_id=? AND state!='prepared'",(job['id'],)):
            if not permits(self,dict(previous),job['id'],application_id):
                raise Blocked('duplicate_or_uncertain','This requisition has a retained application from another worker')
        if application_id is not None:
            if self.db.execute('SELECT 1 FROM archived_applications WHERE id=?',(application_id,)).fetchone():
                raise Blocked('application_changed','Historical application records cannot authorize employer writes')
            reserved=self.application_record(application_id)
            if (not reserved or reserved['job_id']!=job['id']
                    or reserved['state'] not in ('prepared','submitting','awaiting_verification')):
                raise Blocked('application_changed','The current application reservation is not valid for this posting')
        from .util import application_history_key,application_history_keys
        identities=set(application_history_keys(job['url'],job.get('_greenhouse_internal_job_id')))
        match_internal=len(identities)>1
        # Different feeds use /application, /apply, embed and tracked links for
        # the same requisition. Company cooldowns expire; duplicate protection
        # must remain, including rejected and unresolved attempts.
        history=self.db.execute("""SELECT j.url,
            CASE WHEN ? AND json_type(j.payload,'$._greenhouse_internal_job_id')='integer'
                THEN json_extract(j.payload,'$._greenhouse_internal_job_id') END AS internal_job_id
            FROM application_records a CROSS JOIN jobs j ON j.id=a.job_id WHERE a.state!='prepared' AND a.job_id!=?
            UNION ALL SELECT j.url,CASE WHEN ? AND json_type(j.payload,'$._greenhouse_internal_job_id')='integer'
                THEN json_extract(j.payload,'$._greenhouse_internal_job_id') END
            FROM job_decisions d CROSS JOIN jobs j ON j.id=d.job_id WHERE d.decision='manually_applied' AND d.job_id!=?""",
            (match_internal,job['id'],match_internal,job['id']))
        for previous in history:
            if not identities.isdisjoint(application_history_keys(previous['url'],previous['internal_job_id'])):
                raise Blocked('duplicate_or_uncertain','This requisition already has a recorded attempt under another link')
        ck=self.company(job["company"],s)
        if ck in {self.company(x,s) for x in s["skip_companies"]+s["interview_companies"]}:
            raise Blocked("company_blocked")
        all_active=self.application_history(s,('submitting','unknown','confirmed','awaiting_verification'))
        if application_id is not None:
            all_active=[row for row in all_active if row['id']!=application_id]
        # The same employer receipt can mark several discovery links as applied.
        # Count the first record for that requisition while retaining its company aliases.
        manual={}
        for row in self.db.execute("""SELECT d.created,j.company,j.url,j.title,json_extract(j.payload,'$.location') AS location
                FROM job_decisions d JOIN jobs j ON j.id=d.job_id WHERE d.decision='manually_applied'
                ORDER BY d.created,d.job_id"""):
            record=manual.setdefault(application_history_key(row['url']),{
                'state':'manually_applied','created':row['created'],
                'attempted':row['created'],'company_keys':set(),
                'title':row['title'],'location':row['location'],
            })
            record['company_keys'].add(self.company(row['company'],s))
        all_active.extend(manual.values())
        active=[row for row in all_active if ck in row['company_keys']]
        if any(r["state"]=="awaiting_verification" for r in active):
            raise Blocked("company_verification_pending","Complete the earlier application verification first")
        if any(r["state"]=='submitting' or r['state']=='unknown' and s['uncertain_application_scope']=='company' for r in active):
            raise Blocked("company_uncertain","Another submission is in progress, or the configured company-wide uncertainty policy requires reconciliation")
        spam_ids={row[0] for row in self.db.execute("SELECT id FROM application_records WHERE state='not_submitted' AND LOWER(confirmation) LIKE '%possible spam%'")}
        if any(row['id'] in spam_ids and ck in row['company_keys']
                and not permits(self,row,job['id'],application_id)
                for row in self.application_history(s,('not_submitted',))):
            raise Blocked('company_submission_rejected','An earlier submission was rejected as possible spam; complete manually or explicitly review the earlier attempt')
        # One role listed per office is one application: another location of a
        # role already applied to (or still unresolved) is not a new attempt.
        from .util import role_key
        role=role_key(job.get('title',''),job.get('location',''))
        if any(r.get('job_id')!=job['id'] and role_key(r.get('title') or '',r.get('location') or '')==role for r in active):
            raise Blocked('duplicate_role','You already applied to this role at this company under another location listing')
        if s["max_per_company"] and len(active)>=s["max_per_company"]:
            raise Blocked("company_limit")
        local_day=datetime.now(ZoneInfo(s["timezone"])).date()
        daily=[r for r in all_active if datetime.fromisoformat(r["attempted"] or r["created"]).astimezone(ZoneInfo(s["timezone"])).date()==local_day]
        if len(daily)>=s["max_per_day"]:
            raise Blocked("daily_limit")
        if s["company_cooldown_days"] and any(ck in r['company_keys'] for r in daily):
            raise Blocked("company_same_day")
        if s["company_cooldown_days"]:
            cutoff=datetime.now(timezone.utc)-timedelta(days=s["company_cooldown_days"])
            if any(datetime.fromisoformat(r["attempted"] or r["created"])>cutoff for r in active):
                raise Blocked("company_cooldown")

    def prepare(self, job, package):
        from .answers import validate_package
        validate_package(self,job,package)
        from .retry_authorization import check_package,authorization
        claimed_here=check_package(self,job,package,claim=True)
        try:
            return self._prepare_reserved(job,package)
        except BaseException:
            if claimed_here:
                with self.transaction():
                    self.db.execute("UPDATE retry_authorizations SET state='available',owner='' WHERE job_id=? AND state='reserved' AND application_id='' AND owner=?",
                        (job['id'],getattr(self,'retry_owners',{}).get(job['id'],'')))
                self.retry_owners.pop(job['id'],None)
            raise

    def _prepare_reserved(self,job,package):
        from .retry_authorization import authorization
        with self.transaction():
            s=self.settings()
            self._check_budget(job,s)
            prev=self.db.execute("SELECT state FROM applications WHERE job_id=?",(job["id"],)).fetchone()
            if prev and prev[0] != "prepared":
                raise Blocked("duplicate_or_uncertain")
            retry=authorization(self,job['id'])
            aid=digest([job["id"], package,retry['previous_id']]) if retry else digest([job["id"], package])
            self.db.execute("DELETE FROM applications WHERE job_id=? AND state='prepared'",(job["id"],))
            self.db.execute("INSERT INTO applications(id,job_id,company_key,state,package,hash,created,updated) VALUES(?,?,?,'prepared',?,?,?,?)",
                (aid,job["id"],self.company(job["company"]),json.dumps(package),digest(package),now(),now()))
            if retry:self.db.execute('UPDATE retry_authorizations SET application_id=? WHERE previous_id=?',(aid,retry['previous_id']))
            from .application_journey import capture_context
            self.event("prepared",aid,{"package_hash":digest(package),'job_context':capture_context(self,job)})
            if package.get('browser_agent'):
                # Facts edits invalidate the reusable prepared row. Retain the
                # acknowledged UI checkpoint independently so a newly supplied
                # answer cannot cause an earlier remote step to be repeated.
                self.event('browser_agent_checkpoint',job['id'],{'package':package,'package_hash':digest(package)})
        return aid

    def begin_submit(self, aid):
        from .answers import validate_package
        from .policy import eligible
        if not self.db.in_transaction:
            from .rollout import check_connections
            check_connections(self)
        with self.transaction():
            self.checkpoint()
            app=self.db.execute("SELECT * FROM applications WHERE id=?",(aid,)).fetchone()
            if not app or app["state"]!="prepared":
                raise Blocked("invalid_transition")
            s=self.settings()
            if not s["live_enabled"] or not s["onboarding_complete"] or self.missing_setup():
                raise Blocked("not_ready")
            job=json.loads(self.db.execute("SELECT payload FROM jobs WHERE id=?",(app["job_id"],)).fetchone()[0])
            from .rollout import check as check_rollout
            if not check_rollout(self,live=True,job_ids=[job['id']]):
                raise Blocked('rollout_dry_run','This rollout stage only permits preparation')
            from .prior_applications import require_recent_check
            require_recent_check(self,job)
            package=json.loads(app["package"])
            if package.get('browser_agent') and package['browser_agent'].get('complete') is not True:
                raise Blocked('browser_preparation_incomplete','Complete every UI step before final submission')
            if digest(package)!=app["hash"]:
                raise Blocked("package_tampered")
            eligible(job,s,self.facts())
            validate_package(self,job,package)
            self._check_budget(job,s,application_id=aid)
            self.db.execute("UPDATE applications SET state='submitting',attempted=?,updated=? WHERE id=?",(now(),now(),aid))
            self.db.execute("UPDATE retry_authorizations SET state='consumed' WHERE application_id=? AND state='reserved'",(aid,))
            self.db.execute("UPDATE jobs SET status='submitting',reason='',updated=? WHERE id=?",(now(),app['job_id']))
            from .application_journey import capture_context
            self.event("submit_intent",aid,{"hash":app["hash"],'job_context':capture_context(self,job)})
            from .application_evidence import record
            record(self,aid)
        return package

    def begin_verification(self,aid):
        with self.transaction():
            self.checkpoint()
            if not self.settings()['live_enabled']:raise Blocked('paused')
            app=self.db.execute('SELECT state FROM applications WHERE id=?',(aid,)).fetchone()
            challenge=self.db.execute('SELECT * FROM verification_challenges WHERE application_id=?',(aid,)).fetchone()
            if not app or app[0]!='awaiting_verification' or not challenge or challenge['state']!='pending' or challenge['attempts']>=1:
                raise Blocked('verification_not_ready')
            self.db.execute("UPDATE applications SET state='submitting',updated=? WHERE id=?",(now(),aid))
            self.db.execute("UPDATE verification_challenges SET state='verifying',attempts=attempts+1 WHERE application_id=?",(aid,))
            self.event('verification_intent',aid,{})

    def finish(self, aid, state, confirmation="", screenshot=""):
        if state not in ("confirmed","unknown","awaiting_verification","not_submitted"):
            raise ValueError("Invalid outcome")
        with self.transaction():
            r=self.db.execute("SELECT state,job_id FROM applications WHERE id=?",(aid,)).fetchone()
            if not r or r[0]!="submitting":
                raise Blocked("invalid_transition")
            self.db.execute("UPDATE applications SET state=?,updated=?,confirmation=?,screenshot=? WHERE id=?",
                            (state,now(),confirmation[-4000:],screenshot,aid))
            self.db.execute("UPDATE jobs SET status=?,reason=?,updated=? WHERE id=?",
                            (state,"" if state=="confirmed" else "Employer rejected submission; manual action required" if state=='not_submitted' else "Email verification required; application not yet submitted" if state=="awaiting_verification" else "Submission outcome needs reconciliation",now(),r[1]))
            self.db.execute("UPDATE verification_challenges SET state=? WHERE application_id=?",('complete' if state=='confirmed' else 'held' if state=='unknown' else 'pending',aid))
            self.event(state,aid,{"confirmation":confirmation[-4000:],"screenshot":screenshot})
            from .application_evidence import record
            record(self,aid)

    def recover(self):
        with self.transaction():
            self.db.execute("UPDATE captcha_handoffs SET state='closed',command='' WHERE state!='closed'")
            self.db.execute("UPDATE draft_operations SET state='unknown',updated=? WHERE state='intent'",(now(),))
            from .ashby_legacy_guard import protect_legacy_ashby
            protect_legacy_ashby(self)
            from .workday_commission_state import recover_commission
            recover_commission(self)
            from .workday_state import recover_drafts
            recover_drafts(self)
            self.db.execute("UPDATE employer_accounts SET state='uncertain',updated=? WHERE state IN ('creating','signing_in')",(now(),))
            rows=list(self.db.execute("SELECT id,job_id FROM applications WHERE state='submitting'"))
            for r in rows:
                self.db.execute("UPDATE applications SET state='unknown',updated=? WHERE id=?",(now(),r[0]))
                self.db.execute("UPDATE jobs SET status='unknown',reason='Worker stopped after submit intent',updated=? WHERE id=?",(now(),r[1]))
                self.db.execute("UPDATE verification_challenges SET state='held' WHERE application_id=?",(r[0],))
                self.event("crash_recovered",r[0],{"state":"unknown"})
                from .application_evidence import record
                record(self,r[0])
            for r in list(self.db.execute("SELECT id FROM archived_applications WHERE state='submitting'")):
                self.db.execute("UPDATE archived_applications SET state='unknown',updated=? WHERE id=?",(now(),r[0]))
                self.db.execute("UPDATE verification_challenges SET state='held' WHERE application_id=?",(r[0],))
                self.event('crash_recovered',r[0],{'state':'unknown','historical':True})
                from .application_evidence import record
                record(self,r[0])
            self.db.execute("UPDATE runs SET status='interrupted',finished=? WHERE status='running'",(now(),))

    def reconcile(self, aid, submitted: bool, note: str):
        if not isinstance(note,str) or len(note.strip())<10:
            raise ValueError("Describe how you verified the outcome")
        with self.transaction():
            r=self.db.execute("SELECT state,job_id FROM application_records WHERE id=?",(aid,)).fetchone()
            if not r or r[0] not in ("unknown","awaiting_verification"):
                raise ValueError("Only uncertain or verification-pending submissions can be reconciled")
            state="confirmed" if submitted else "not_submitted"
            historical=bool(self.db.execute('SELECT 1 FROM archived_applications WHERE id=?',(aid,)).fetchone())
            table='archived_applications' if historical else 'applications'
            if historical:
                self.event('historical_application_reconciled',aid,{'previous_application':self.application_record(aid),'submitted':submitted,'note':note})
            self.db.execute('UPDATE '+table+' SET state=?,confirmation=?,updated=? WHERE id=?',(state,note,now(),aid))
            if not historical:
                self.db.execute("UPDATE jobs SET status=?,reason=?,updated=? WHERE id=?",(state,note,now(),r[1]))
            self.event("human_reconciliation",aid,{"submitted":submitted,"note":note})
            from .application_evidence import record
            record(self,aid)
        # A not-submitted outcome is deliberately not retried automatically.

    def retry_not_submitted(self, aid, note, approved_package=None):
        if not isinstance(note,str) or len(note.strip())<10:raise ValueError('Explain why this application can be retried')
        with self.transaction():
            app=self.db.execute('SELECT * FROM applications WHERE id=?',(aid,)).fetchone()
            if not app or app['state']!='not_submitted':raise ValueError('Reconcile as not submitted before retrying')
            self.check_job_decision(app['job_id'])
            from .answers import validate_package
            from .retry_authorization import source_revision
            job=json.loads(self.db.execute('SELECT payload FROM jobs WHERE id=?',(app['job_id'],)).fetchone()[0])
            approved_package=json.loads(app['package']) if approved_package is None else approved_package
            validate_package(self,job,approved_package)
            columns=APPLICATION_COLUMNS.split(',')
            self.db.execute('INSERT INTO archived_applications VALUES('+','.join('?' for _ in range(len(columns)+1))+')',
                            (*[app[k] for k in columns],'explicit_retry'))
            self.db.execute('INSERT INTO retry_authorizations VALUES(?,?,?,?,?,?,?)',
                (aid,app['job_id'],digest(approved_package),source_revision(self,app['job_id']),'available','',''))
            # Preserve the entire prior attempt before freeing the unique job slot.
            self.event('application_retry_requested',aid,{'previous_application':dict(app),'note':note})
            self.db.execute('DELETE FROM verification_challenges WHERE application_id=?',(aid,))
            self.db.execute('DELETE FROM applications WHERE id=?',(aid,))
            self.db.execute("UPDATE jobs SET status='discovered',reason='',updated=? WHERE id=?",(now(),app['job_id']))
            return app['job_id']

    def renew_retry_authorization(self,aid,note,package):
        """Explicitly replace an unused approval; never release a reservation."""
        if not isinstance(note,str) or len(note.strip())<10:raise ValueError('Explain the renewed package approval')
        from .answers import validate_package
        from .retry_authorization import source_revision
        with self.transaction():
            app=self.db.execute('SELECT * FROM archived_applications WHERE id=?',(aid,)).fetchone()
            auth=self.db.execute('SELECT * FROM retry_authorizations WHERE previous_id=?',(aid,)).fetchone()
            if (not app or app['state']!='not_submitted' or not auth or auth['state']!='available'
                    or self.db.execute('SELECT 1 FROM applications WHERE job_id=?',(app['job_id'],)).fetchone()):
                raise ValueError('Only an unused, unreserved retry approval can be renewed')
            job=json.loads(self.db.execute('SELECT payload FROM jobs WHERE id=?',(app['job_id'],)).fetchone()[0])
            self.check_job_decision(job['id']);validate_package(self,job,package)
            self.event('retry_authorization_renewed',aid,{'previous_authorization':dict(auth),'note':note,'package_hash':digest(package)})
            self.db.execute('UPDATE retry_authorizations SET package_hash=?,source_revision=? WHERE previous_id=?',
                            (digest(package),source_revision(self,job['id']),aid))
            return job['id']

    def retain_applications(self, records, *, origin):
        """Retain independently recorded attempts without replacing the current job slot.

        This operator-only import requires a paused, idle worker. Source records
        retain their identities and payloads; they never receive execution grants.
        """
        if not isinstance(origin,str) or not origin.strip() or len(origin)>200:
            raise ValueError('Name the private source snapshot')
        columns=APPLICATION_COLUMNS.split(',')
        with worker_lock(self.root),self.transaction():
            if self.settings()['live_enabled']:raise ValueError('Pause applications before importing history')
            count=0
            for record in records:
                if not isinstance(record,dict) or set(record)!=set(columns):
                    raise ValueError('Choose complete original application records')
                if (any(not isinstance(record[k],str) or not record[k] for k in columns[:8])
                        or record['state'] not in {'prepared','submitting','unknown','awaiting_verification','confirmed','not_submitted'}
                        or any(record[k] is not None and not isinstance(record[k],str) for k in columns[8:])
                        or not self.db.execute('SELECT 1 FROM jobs WHERE id=?',(record['job_id'],)).fetchone()):
                    raise ValueError('Invalid original application record')
                try:
                    for key in ('created','updated','attempted'):
                        if record[key] is not None and datetime.fromisoformat(record[key]).utcoffset() is None:
                            raise ValueError('Missing timestamp timezone')
                except ValueError:
                    raise ValueError('Original application timestamps must include a timezone') from None
                existing=self.application_record(record['id'])
                if existing:
                    if any(existing[k]!=record[k] for k in columns):raise ValueError('Application identity conflicts with retained history')
                    continue
                self.db.execute('INSERT INTO archived_applications VALUES('+','.join('?' for _ in range(len(columns)+1))+')',
                                (*[record[k] for k in columns],origin))
                count+=1
            self.event('application_history_imported','migration',{'origin':origin,'records':count})
            return count

    def application_record(self, aid):
        if not isinstance(aid,str) or not aid or len(aid)>100:
            raise ValueError('Choose an existing application record')
        row=self.db.execute('SELECT * FROM application_records WHERE id=?',(aid,)).fetchone()
        if not row:return None
        result=dict(row)
        receipt=self.db.execute('SELECT * FROM connection_receipts WHERE application_id=?',(aid,)).fetchone()
        if receipt:result['connection_receipt']=dict(receipt)
        return result

    def snapshot(self,material_offset=0,include_packages=True,question_limit=None,*,material_search='',material_status='all'):
        from .materials import basic_context
        if type(material_offset) is not int or not 0<=material_offset<=1000000:raise ValueError("Invalid material page")
        if question_limit is not None and (type(question_limit) is not int or not 1<=question_limit<=100):raise ValueError('Invalid question limit')
        from .material_ledger import search_materials
        material_page=search_materials(self,search=material_search,status=material_status,offset=material_offset)
        def rows(q,parameters=()): return [dict(x) for x in self.db.execute(q,parameters)]
        from .presentation import attention_sql,actionable_question_sql
        condition,parameters=attention_sql('j')
        question_condition,question_parameters=actionable_question_sql('q',self.settings()['allowed_application_ats'])
        priority=f"({condition} OR EXISTS(SELECT 1 FROM questions q WHERE q.job_id=j.id AND {question_condition}))"
        from .saved_views import list_views
        from .context_inbox import open_needs
        return {"basic_context":basic_context(self),"context_needs":open_needs(self),"saved_views":list_views(self),"settings":self.settings(),"templates":self.templates(),"facts":self.facts(False),"missing_setup":self.missing_setup(),
                # Rank compact metadata first. Fetch the large posting payload
                # only for the selected page, preserving attention and fit order.
                "jobs":rows(f"""WITH ranked AS (
                    SELECT j.id,{priority} AS attention,j.score,j.first_seen FROM jobs j
                    ORDER BY attention DESC,j.score DESC,j.first_seen DESC LIMIT 500
                ) SELECT j.* FROM ranked JOIN jobs j ON j.id=ranked.id
                  ORDER BY ranked.attention DESC,ranked.score DESC,ranked.first_seen DESC""",(*parameters,*question_parameters)),
                "applications":rows(f"SELECT {'*' if include_packages else APPLICATION_METADATA} FROM application_records ORDER BY (state IN ('unknown','awaiting_verification')) DESC,created DESC LIMIT 500"),
                "questions":rows("SELECT q.* FROM questions q WHERE "+question_condition+" ORDER BY q.rowid" + (" LIMIT ?" if question_limit is not None else ''), (*question_parameters,question_limit) if question_limit is not None else question_parameters),
                "runs":rows("SELECT * FROM runs ORDER BY started DESC LIMIT 30"),
                "sources":rows("SELECT * FROM sources ORDER BY (error!='') DESC,checked DESC,id LIMIT 100"),
                "employer_accounts":rows("SELECT * FROM employer_accounts ORDER BY (state IN ('uncertain','creating','signing_in')) DESC,updated DESC,id LIMIT 100"),
                "documents":[{**row,'available':self.document_available(row['kind'])} for row in rows("SELECT * FROM documents")],"materials":material_page["materials"],"material_count":material_page["total"],"material_offset":material_page["offset"],"material_total":material_page["library_total"],"material_search":material_page["search"],"material_status":material_page["status"]}


@contextlib.contextmanager
def worker_lock(root: Path, name="worker"):
    private_dir(root)
    path=root / (name + ".lock")
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise Blocked("worker_busy")
        yield
    finally:
        os.close(fd)
