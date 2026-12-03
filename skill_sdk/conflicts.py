"""Version-pair evidence and trusted resolution for frozen workflow sections."""
import uuid


SCHEMA = """
CREATE TABLE IF NOT EXISTS conflicts (
    id TEXT PRIMARY KEY, run TEXT NOT NULL REFERENCES runs(id),
    left_step TEXT NOT NULL, left_revision INTEGER NOT NULL, left_excerpt TEXT NOT NULL,
    right_step TEXT NOT NULL, right_revision INTEGER NOT NULL, right_excerpt TEXT NOT NULL,
    reason TEXT NOT NULL,
    UNIQUE (run,left_step,left_revision,left_excerpt,right_step,right_revision,right_excerpt,reason),
    FOREIGN KEY(run,left_step,left_revision) REFERENCES candidates(run,step,revision),
    FOREIGN KEY(run,right_step,right_revision) REFERENCES candidates(run,step,revision)
);
CREATE TABLE IF NOT EXISTS conflict_decisions (
    conflict TEXT NOT NULL REFERENCES conflicts(id), left_revision INTEGER NOT NULL,
    right_revision INTEGER NOT NULL, explanation TEXT NOT NULL, event INTEGER NOT NULL REFERENCES events(id),
    client TEXT NOT NULL, message TEXT NOT NULL, UNIQUE(client,message),
    PRIMARY KEY(conflict,left_revision,right_revision)
);
"""


class FrozenConflicts:
    def _conflict(self, conn, row):
        sides = {}
        ready = True
        for key in ('left', 'right'):
            step = row[key + '_step']
            candidate = self._latest(conn, row['run'], step)
            frozen = candidate['state'] == 'frozen'
            ready = ready and frozen
            sides[key] = dict(step_id=step, revision=candidate['revision'],
                              excerpt=row[key + '_excerpt'], original_revision=row[key + '_revision'],
                              text=self._verified(conn, candidate) if frozen else '')
        accepted = conn.execute('SELECT explanation FROM conflict_decisions WHERE conflict=? '
                                'AND left_revision=? AND right_revision=?',
                                (row['id'], sides['left']['revision'], sides['right']['revision'])).fetchone()
        status = ('resolved' if accepted else 'open') if ready else 'needs_revision'
        return dict(conflict_id=row['id'], run_id=row['run'], reason=row['reason'], **sides,
                    status=status, explanation=accepted['explanation'] if status == 'resolved' else None)

    def _conflicts(self, conn, run_id):
        rows = conn.execute('SELECT * FROM conflicts WHERE run=? ORDER BY rowid', (run_id,))
        return [self._conflict(conn, row) for row in rows]

    def _assert_reconciled(self, conn, run_id):
        for conflict in self._conflicts(conn, run_id):
            if conflict['status'] != 'resolved':
                left, right = conflict['left'], conflict['right']
                raise ValueError(f"Unresolved conflict {conflict['conflict_id']} between "
                                 f"{left['step_id']} v{left['revision']} and "
                                 f"{right['step_id']} v{right['revision']}: {conflict['reason']}")

    def conflicts(self, run_id):
        with self._connection() as conn:
            self._run(conn, run_id)
            return self._conflicts(conn, run_id)

    def flag_conflict(self, run_id, left_step, left_revision, left_excerpt,
                      right_step, right_revision, right_excerpt, reason):
        if left_step == right_step or '@final' in (left_step, right_step):
            raise ValueError('Select two distinct source sections')
        if not all(isinstance(s, str) and s.strip() for s in (left_excerpt, right_excerpt, reason)):
            raise ValueError('Both exact excerpts and a reason are required')
        with self._connection(True) as conn:
            for step, revision, excerpt in [(left_step, left_revision, left_excerpt),
                                            (right_step, right_revision, right_excerpt)]:
                candidate = self._latest(conn, run_id, step)
                if not candidate or candidate['revision'] != revision:
                    raise ValueError(f'Stale conflict section {step} v{revision}')
                if excerpt not in self._verified(conn, candidate):
                    raise ValueError(f'Excerpt missing from frozen section {step} v{revision}')
            fields = (run_id,left_step,left_revision,left_excerpt,right_step,right_revision,right_excerpt,reason)
            existing = conn.execute('SELECT * FROM conflicts WHERE run=? AND left_step=? AND left_revision=? '
                                    'AND left_excerpt=? AND right_step=? AND right_revision=? AND right_excerpt=? '
                                    'AND reason=?', fields).fetchone()
            if existing:
                return self._conflict(conn, existing)
            ident = uuid.uuid4().hex
            conn.execute('INSERT INTO conflicts VALUES(?,?,?,?,?,?,?,?,?)', (ident, *fields))
            self._event(conn, run_id, '.decision-log', 'conflict_flagged', left_step, left_revision,
                        dict(conflict_id=ident, reason=reason, left_excerpt=left_excerpt,
                             right_step=right_step, right_revision=right_revision, right_excerpt=right_excerpt))
            row = conn.execute('SELECT * FROM conflicts WHERE id=?', (ident,)).fetchone()
            return self._conflict(conn, row)

    def host_resolve_conflict(self, run_id, conflict_id, left_revision, right_revision,
                              explanation, *, message_id, client):
        if not (self.host_owned or (self.chat_owned and client == "chat")) or not client or not message_id:
            raise ValueError('Trusted host required for reconciliation')
        if not isinstance(explanation, str) or not explanation.strip():
            raise ValueError('A user explanation is required')
        with self._connection(True) as conn:
            row = conn.execute('SELECT * FROM conflicts WHERE run=? AND id=?', (run_id,conflict_id)).fetchone()
            if not row:
                raise ValueError('Unknown conflict')
            conflict = self._conflict(conn, row)
            prior = conn.execute('SELECT conflict,left_revision,right_revision,explanation '
                                 'FROM conflict_decisions WHERE client=? AND message=?',
                                 (client,message_id)).fetchone()
            if prior:
                if tuple(prior) != (conflict_id,left_revision,right_revision,explanation):
                    raise ValueError('Host event already bound to another decision')
                return conflict
            if (conflict['status'] != 'open' or conflict['left']['revision'] != left_revision or
                    conflict['right']['revision'] != right_revision):
                raise ValueError('Conflict presentation is stale; review both current frozen versions')
            if conn.execute('SELECT 1 FROM receipts WHERE client=? AND message=?', (client,message_id)).fetchone():
                raise ValueError('Host event already bound to a section decision')
            event = self._event(conn, run_id, '.decision-log', 'conflict_resolved', row['left_step'], left_revision,
                                dict(conflict_id=conflict_id, right_step=row['right_step'],
                                     right_revision=right_revision, explanation=explanation,
                                     client=client,message_id=message_id))
            conn.execute('INSERT INTO conflict_decisions VALUES(?,?,?,?,?,?,?)',
                         (conflict_id,left_revision,right_revision,explanation,event,client,message_id))
            return self._conflict(conn, row)
