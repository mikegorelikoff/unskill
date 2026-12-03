"""Transactional workflow state. A trusted host must isolate its own SQLite file."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .conflicts import FrozenConflicts, SCHEMA as CONFLICT_SCHEMA


FINAL_STEP = "@final"


class StateError(ValueError):
    """An operation conflicts with the persisted workflow contract."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, skill TEXT NOT NULL, version TEXT NOT NULL, task TEXT NOT NULL,
    steps TEXT NOT NULL, pins TEXT NOT NULL, inputs TEXT NOT NULL,
    cursor INTEGER NOT NULL, status TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activations (
    activation_key TEXT PRIMARY KEY, run TEXT NOT NULL UNIQUE REFERENCES runs(id), fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    run TEXT NOT NULL REFERENCES runs(id), step TEXT NOT NULL, revision INTEGER NOT NULL,
    body TEXT NOT NULL, sha TEXT NOT NULL, question TEXT NOT NULL, state TEXT NOT NULL,
    issues TEXT NOT NULL, PRIMARY KEY(run,step,revision)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id), kind TEXT NOT NULL,
    action TEXT NOT NULL, step TEXT, revision INTEGER, detail TEXT NOT NULL, instant TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    client TEXT NOT NULL, message TEXT NOT NULL, run TEXT NOT NULL, step TEXT NOT NULL,
    revision INTEGER NOT NULL, decision TEXT NOT NULL, sha TEXT NOT NULL, reason TEXT NOT NULL,
    event INTEGER NOT NULL REFERENCES events(id), PRIMARY KEY(client,message),
    FOREIGN KEY(run,step,revision) REFERENCES candidates(run,step,revision)
);
"""


def _time():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _markers(run, revision):
    return f'<!-- sdk-section {run} v{revision} -->', '<!-- /sdk-section -->'


def _body(row):
    start, end = _markers(row['run'], row['revision'])
    wrapped = row['body']
    if (wrapped.count(start) != 1 or wrapped.count(end) != 1 or
            not wrapped.startswith(start) or not wrapped.endswith(end)):
        raise StateError('section boundaries are ambiguous or missing')
    text = wrapped[len(start):-len(end)]
    if _digest(text) != row['sha']:
        raise StateError('section digest mismatch')
    return text


def _source_contract(step):
    """Only parse declarative structure. Host validation never imports pack code."""
    from . import kdl
    from .constraints import check_contract

    if 'contract' not in step:
        return None
    nodes = kdl.parse(step['contract'])
    if len(nodes) != 1 or nodes[0].name != 'step' or nodes[0].args != [step['id']]:
        raise StateError('Expected the contract of the exact step being activated')
    node = nodes[0]
    for prop in ('recipient', 'hook', 'on_reject'):
        if step.get(prop) != node.props.get(prop):
            raise StateError(f'Pinned contract disagrees with step {prop}')
    unknown = {c.name for c in node.children} - {'require','reference','perspective','pass','heading','length'}
    if unknown:
        raise StateError(f'Unknown step contract rules: {sorted(unknown)}')
    check_contract(node)
    return node


class State(FrozenConflicts):
    def __init__(self, db: Path, *, host_owned=False, chat_owned=False):
        self.db = Path(db)
        self.host_owned = host_owned
        self.chat_owned = chat_owned
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(_SCHEMA + CONFLICT_SCHEMA)

    @contextmanager
    def _connection(self, write=False):
        conn = sqlite3.connect(self.db, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield conn
            conn.commit()
        finally:
            conn.close()  # SQLite rolls back uncommitted changes on exceptions.

    @staticmethod
    def _run(conn, run_id):
        row = conn.execute('SELECT * FROM runs WHERE id=?', (run_id,)).fetchone()
        if row is None:
            raise StateError('unknown run')
        return row

    @staticmethod
    def _latest(conn, run_id, step):
        return conn.execute('SELECT * FROM candidates WHERE run=? AND step=? '
                            'ORDER BY revision DESC LIMIT 1', (run_id, step)).fetchone()

    @staticmethod
    def _event(conn, run_id, kind, action, step, revision, detail):
        now = _time()
        conn.execute('UPDATE runs SET updated=? WHERE id=?', (now, run_id))
        return conn.execute('INSERT INTO events(run,kind,action,step,revision,detail,instant) '
                            'VALUES(?,?,?,?,?,?,?)', (run_id, kind, action, step, revision,
                                                       _json(detail), now)).lastrowid

    def start(self, skill, version, task, steps, pins=None, activation_key=None, initial=None):
        if initial is None:
            initial = {}
        if not isinstance(initial, dict) or any(not isinstance(k, str) or not k or k.startswith('@') for k in initial):
            raise StateError('Initial inputs must be a mapping of named workflow fields')
        if activation_key is not None and (not isinstance(activation_key, str) or not activation_key.strip()):
            raise StateError('An activation key must be a nonempty string')
        ids = [step['id'] for step in steps]
        if not ids or not all(isinstance(s, str) and s for s in ids) or len(set(ids)) != len(ids):
            raise StateError('workflow requires unique, nonempty step IDs')
        if FINAL_STEP in ids:
            from . import kdl, workflow
            final = steps[-1]
            if len(steps) < 2 or final['id'] != FINAL_STEP or final.get('recipient') != 'human':
                raise StateError('Final handoff must be last and require a human decision')
            if final.get('on_reject') not in ids[:-1]:
                raise StateError('Final rejection must return to a source step')
            nodes = kdl.parse(final.get('contract', ''))
            if len(nodes) != 1 or nodes[0].name != 'final' or nodes[0].props.get('approval') not in ('human',True):
                raise StateError('Missing human approval contract for final document')
            workflow.check_contract(nodes[0])
            includes = [workflow.arg(n) for n in workflow.of(nodes[0].children,'include')]
            if len(includes) != len(set(includes)) or set(includes) - set(ids[:-1]):
                raise StateError('Invalid final section order')
        for step in steps:
            if step['id'] != FINAL_STEP:
                _source_contract(step)
            if step.get('recipient') not in ('agent', 'human'):
                raise StateError('recipient must be agent or human')
            if step.get('on_reject') and step['on_reject'] not in ids[:ids.index(step['id'])+1]:
                raise StateError('rejection route must lead to the producer or a preceding step')
        run_id = uuid.uuid4().hex
        with self._connection(True) as conn:
            if activation_key is not None:
                request = [skill, version, task, steps, pins or {}, initial]
                fingerprint = _digest(json.dumps(request, ensure_ascii=False, sort_keys=True, allow_nan=False))
                existing = conn.execute('SELECT run,fingerprint FROM activations WHERE activation_key=?',
                                        (activation_key,)).fetchone()
                if existing:
                    if existing['fingerprint'] != fingerprint:
                        raise StateError('Activation key is already bound to another workflow request')
                    return self._snapshot(conn, existing['run'])
            conn.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)', (
                run_id, skill, version, task, _json(steps), _json(pins or {}), _json(initial), 0, 'active', _time()))
            if activation_key is not None:
                conn.execute('INSERT INTO activations VALUES(?,?,?)', (activation_key,run_id,fingerprint))
            self._event(conn, run_id, '.changelog', 'started', ids[0], None, {'version': version})
            return self._snapshot(conn, run_id)

    def _snapshot(self, conn, run_id):
        row = self._run(conn, run_id)
        steps = json.loads(row['steps'])
        step_id = steps[row['cursor']]['id'] if row['cursor'] < len(steps) else None
        result = {key: row[key] for key in ('skill', 'version', 'task', 'status', 'updated')}
        result.update(run_id=run_id, steps=steps, step_id=step_id, inputs=json.loads(row['inputs']),
                      pins=json.loads(row['pins']), candidate=None)
        candidate = self._latest(conn, run_id, step_id) if step_id else None
        if candidate:
            body = self._verified(conn, candidate) if candidate['state'] == 'frozen' else _body(candidate)
            result['candidate'] = dict(step_id=step_id, revision=candidate['revision'], text=body,
                                       sha256=candidate['sha'], question=candidate['question'],
                                       state=candidate['state'], issues=json.loads(candidate['issues']))
            events = conn.execute('SELECT id,kind FROM events WHERE run=? AND step=? ORDER BY id',
                                  (run_id, step_id))
            result['candidate']['journal_refs'] = [dict(id=e['id'], journal=e['kind']) for e in events]
        return result

    def snapshot(self, run_id):
        with self._connection() as conn:
            return self._snapshot(conn, run_id)

    def runs(self, skill, task=None, page=1, limit=10):
        if min(limit, page) < 1:
            raise StateError('limit and page must be positive')
        query = " FROM runs WHERE skill=? AND status <> 'complete'"
        args = [skill]
        if task is not None:
            query += ' AND task=?'
            args.append(task)
        with self._connection() as conn:
            count = conn.execute('SELECT COUNT(*)' + query, args).fetchone()[0]
            pages = (count + limit - 1) // limit
            if page > max(1, pages):
                raise StateError('page out of range')
            rows = conn.execute('SELECT id' + query + ' ORDER BY updated DESC,id LIMIT ? OFFSET ?',
                                [*args, limit, (page-1)*limit])
            matches = [self._snapshot(conn, row['id']) for row in rows]
            return dict(runs=matches, count=count, pages=pages, page=page, limit=limit)

    def set_input(self, run_id, key, value, *, expected_step=None):
        with self._connection(True) as conn:
            row = self._run(conn, run_id)
            if expected_step is not None:
                self._active_step(row, expected_step)
            if row['status'] not in ('active', 'needs_revision'):
                raise StateError('input cannot change during a handoff or after completion')
            inputs = json.loads(row['inputs'])
            inputs[key] = value
            conn.execute('UPDATE runs SET inputs=?,updated=? WHERE id=?', (_json(inputs), _time(), run_id))
            return self._snapshot(conn, run_id)

    @staticmethod
    def _active_step(row, step_id):
        steps = json.loads(row['steps'])
        if row['cursor'] >= len(steps) or steps[row['cursor']]['id'] != step_id:
            raise StateError('stale step; resume the run for its current handoff')
        return steps[row['cursor']]

    def submit(self, run_id, step_id, text, issues=()):
        if step_id == FINAL_STEP:
            raise StateError('The final document is assembled from accepted sections')
        with self._connection(True) as conn:
            run = self._run(conn, run_id)
            step = self._active_step(run, step_id)
            from .constraints import verify
            contract = _source_contract(step)
            problems = list(issues)
            if contract is not None:
                for finding in verify(text, contract):
                    if finding not in problems:
                        problems.append(finding)
            return self._submit(conn, run_id, step, text, problems)

    def _submit(self, conn, run_id, step, text, issues):
        step_id = step['id']
        old = self._latest(conn, run_id, step_id)
        if old and old['state'] == 'frozen':
            raise StateError('frozen section requires host-authorized unfreeze')
        retry = old and old['state'] in ('pending', 'failed') and _body(old) == text
        revision = old['revision'] if retry else (old['revision'] + 1 if old else 1)
        start, end = _markers(run_id, revision)
        if start in text or end in text:
            raise StateError('section text collides with its boundary markers')
        state = 'failed' if issues else 'pending'
        question = step.get('question') or f'Accept {step_id} v{revision}?'
        if retry:
            if old['state'] == state and json.loads(old['issues']) == issues:
                return self._snapshot(conn, run_id)
            conn.execute('UPDATE candidates SET state=?, issues=? WHERE run=? AND step=? AND revision=?',
                         (state, _json(issues), run_id, step_id, revision))
        else:
            conn.execute('INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?)', (
                run_id, step_id, revision, start+text+end, _digest(text), question, state, _json(issues)))
            self._event(conn, run_id, '.changelog', 'submitted', step_id, revision, {'sha256': _digest(text)})
        evidence = {'issues': issues, 'structure': 'state_checked' if 'contract' in step else 'no_pinned_contract'}
        hook = step.get('hook', 'writer-submit-structure')
        if hook != 'writer-submit-structure':
            evidence['hook'] = {'name': hook, 'evidence': 'agent_reported'}
        self._event(conn, run_id, '.decision-log', 'validation', step_id, revision, evidence)
        conn.execute('UPDATE runs SET status=? WHERE id=?', ('needs_revision' if issues else 'pending', run_id))
        return self._snapshot(conn, run_id)

    def review(self, run_id, step_id, revision, decision, reason=''):
        with self._connection(True) as conn:
            run = self._run(conn, run_id)
            step = self._active_step(run, step_id)
            if step['recipient'] != 'agent':
                raise StateError('trusted host required for a human decision')
            self._decide(conn, run, step, revision, decision, reason)
            return self._snapshot(conn, run_id)

    def _next_step(self, conn, run, steps):
        for step in steps[run['cursor'] + 1:]:
            step_id = step['id']
            if step_id == FINAL_STEP:
                # The assembled document depends on the corrected source versions.
                return step_id, 'active'
            current = self._latest(conn, run['id'], step_id)
            if current is None:
                return step_id, 'active'
            if current['state'] == 'frozen':
                self._verified(conn, current)
            elif current['state'] == 'accepted':
                _body(current)
            else:
                status = 'pending' if current['state'] == 'pending' else 'needs_revision'
                return step_id, status
        return None, 'complete'

    def _decide(self, conn, run, step, revision, decision, reason, receipt=None):
        run_id, step_id = run['id'], step['id']
        candidate = self._latest(conn, run_id, step_id)
        if not candidate or candidate['revision'] != revision:
            latest = candidate['revision'] if candidate else None
            raise StateError(f'stale section version; current revision: {latest}')
        _body(candidate)
        steps = json.loads(run['steps'])
        if decision == 'unfreeze':
            if candidate['state'] != 'frozen' or not receipt:
                raise StateError('only a frozen version can be unfrozen by its trusted host')
            self._verified(conn, candidate)
            state, status, target = 'unfrozen', 'needs_revision', step_id
            if step_id == FINAL_STEP:
                # A thawed document goes back to its producer. Preserve an earlier
                # active correction if another section has already been reopened.
                if run['cursor'] < len(steps) - 1:
                    target, status = steps[run['cursor']]['id'], run['status']
                elif run['cursor'] == len(steps):
                    target = step['on_reject']
            else:
                if run['cursor'] < [s['id'] for s in steps].index(step_id):
                    # Another correction or handoff already precedes this section.
                    target, status = steps[run['cursor']]['id'], run['status']
                conn.execute("UPDATE candidates SET state='superseded' WHERE run=? AND step=? AND state='pending'",
                             (run_id, FINAL_STEP))
        else:
            self._active_step(run, step_id)
            if run['status'] != 'pending' or candidate['state'] != 'pending':
                raise StateError('a successful validation is required for handoff')
            if decision == 'accept':
                if step_id == FINAL_STEP:
                    self._assert_reconciled(conn, run_id)
                state = 'frozen' if receipt else 'accepted'
                target, status = self._next_step(conn, run, steps)
            elif decision == 'reject':
                state, status, target = 'rejected', 'needs_revision', step.get('on_reject') or step_id
            else:
                raise StateError('unknown review decision')
        detail = {'reason': reason, 'sha256': candidate['sha']}
        if receipt:
            detail.update(client=receipt[0], message_id=receipt[1])
        event = self._event(conn, run_id, '.decision-log', decision, step_id, revision, detail)
        if receipt:
            conn.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?,?)', (
                *receipt, run_id, step_id, revision, decision, candidate['sha'], reason, event))
        conn.execute('UPDATE candidates SET state=? WHERE run=? AND step=? AND revision=?',
                     (state, run_id, step_id, revision))
        cursor = [s['id'] for s in steps].index(target) if target else len(steps)
        conn.execute('UPDATE runs SET cursor=?,status=? WHERE id=?', (cursor,status,run_id))

    def host_decide(self, run_id, step_id, revision, decision, *, message_id, client, sha256, reason=''):
        """Private host entry point; host authenticates the event and owns DB and executable."""
        if not (self.host_owned or (self.chat_owned and client == "chat")) or not client or not message_id:
            raise StateError('trusted host required')
        with self._connection(True) as conn:
            run = self._run(conn, run_id)
            if conn.execute('SELECT 1 FROM conflict_decisions WHERE client=? AND message=?',
                            (client,message_id)).fetchone():
                raise StateError('Host event already bound to reconciliation')
            prior = conn.execute('SELECT run,step,revision,decision,sha,reason FROM receipts WHERE '
                                 'client=? AND message=?', (client,message_id)).fetchone()
            if prior:
                if tuple(prior) != (run_id,step_id,revision,decision,sha256,reason):
                    raise StateError('receipt already bound to another decision')
                return self._snapshot(conn, run_id)
            step = next((s for s in json.loads(run['steps']) if s['id'] == step_id), None)
            if not step or step['recipient'] != 'human':
                raise StateError('human recipient required')
            candidate = self._latest(conn, run_id, step_id)
            if not candidate or candidate['sha'] != sha256 or candidate['revision'] != revision:
                raise StateError('stale presentation; resume for current text and revision')
            self._decide(conn, run, step, revision, decision, reason, (client,message_id))
            return self._snapshot(conn, run_id)

    def _verified(self, conn, candidate):
        if not (self.host_owned or self.chat_owned) or candidate['state'] != 'frozen':
            raise StateError('trusted host with a frozen section required')
        receipt = conn.execute("SELECT 1 FROM receipts JOIN events ON events.id=receipts.event "
                               "WHERE receipts.run=? AND receipts.step=? AND receipts.revision=? "
                               "AND receipts.sha=? AND decision='accept' AND events.action='accept' "
                               "AND events.run=receipts.run AND events.revision=receipts.revision "
                               "AND events.step=receipts.step", (candidate['run'], candidate['step'],
                                                                candidate['revision'], candidate['sha'])).fetchone()
        if not receipt:
            raise StateError('matching human acceptance record missing')
        return _body(candidate)

    def frozen(self, run_id, step_id, revision):
        with self._connection() as conn:
            candidate = self._latest(conn, run_id, step_id)
            if not candidate or candidate['revision'] != revision:
                raise StateError('expected frozen revision is no longer current')
            if step_id == FINAL_STEP:
                self._assert_reconciled(conn, run_id)
            return self._verified(conn, candidate)

    def journal(self, run_id):
        with self._connection() as conn:
            self._run(conn, run_id)
            rows = conn.execute('SELECT * FROM events WHERE run=? ORDER BY id', (run_id,))
            return [dict(dict(row), detail=json.loads(row['detail'])) for row in rows]

    def sections(self, run_id):
        with self._connection() as conn:
            run = self._run(conn, run_id)
            if run['status'] != 'complete':
                raise StateError('run still requires a handoff')
            self._assert_reconciled(conn, run_id)
            return self._sections(conn, run_id, json.loads(run['steps']))

    def _sections(self, conn, run_id, steps):
        sections = {}
        for step in steps:
            candidate = self._latest(conn, run_id, step['id'])
            if not candidate:
                raise StateError('required result is missing')
            if step['recipient'] == 'human':
                text = self._verified(conn, candidate)
            elif candidate['state'] == 'accepted':
                text = _body(candidate)
            else:
                raise StateError('required result has no current acceptance')
            sections[step['id']] = text
        return sections

    def final(self, run_id, separator='\n\n'):
        sections = self.sections(run_id)
        if FINAL_STEP in sections:
            return sections[FINAL_STEP]
        return separator.join(sections.values())

    def prepare_final(self, run_id):
        """Assemble from authoritative section records inside the review transaction."""
        from . import kdl, workflow

        with self._connection(True) as conn:
            run = self._run(conn, run_id)
            step = self._active_step(run, FINAL_STEP)
            self._assert_reconciled(conn, run_id)
            source_steps = json.loads(run['steps'])[:-1]
            sections = self._sections(conn, run_id, source_steps)
            contract, = kdl.parse(step['contract'])
            order = [workflow.arg(n) for n in workflow.of(contract.children, 'include')] or list(sections)
            text = workflow.assembled_markdown({'final': contract, 'order': order}, sections)
            issues = workflow.verify(text, contract)
            result = self._submit(conn, run_id, step, text, issues)
            if issues:
                target = step['on_reject']
                cursor = next(i for i,s in enumerate(source_steps) if s['id'] == target)
                self._event(conn, run_id, '.decision-log', 'final_validation_failed', target, None,
                            {'issues': issues, 'revision': result['candidate']['revision']})
                conn.execute("UPDATE runs SET cursor=?,status='needs_revision' WHERE id=?", (cursor,run_id))
                return self._snapshot(conn, run_id)
            return result
