"""Counted sessions through installed commands. Only disposable native fixtures."""
import hashlib
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import test_handoff as h
from test_desktop_054 import ALPHA, append, event, pair
from test_handoff_053 import completed, WIN, CHILD
from test_evidence import frozen, spec_for
from runtime import QUESTIONS

HERE = Path(__file__).resolve().parents[1]
ROLES = ('CTRL', 'PM', 'FE', 'BE', 'QA', 'REV', 'OPS')
STEPS = ('stop', 'receive', 'yield', 'take', 'confirm')
CAP = dict(zip(ROLES, [3, 2, 2, 2, 1, 1, 1]))


def name(role, generation):
    return '11111111-1111-7111-8111-%06d%06d' % (ROLES.index(role), generation)


def rows(thread, turn):
    r, t = pair(thread, turn)
    label = 'turn-' + str(turn)
    r['payload'].update(turn_id=label, root_turn_id=label)
    return [r, t, event('event_msg', type='task_complete', turn_id=label)]


def make(root, logs, thread, count):
    def header(**kw):
        return h.head(root, thread, session_id=thread, originator='Codex Desktop',
                      cli_version=ALPHA, history_mode='paginated', context_window={'window_id': WIN[0]}, **kw)
    first = logs / '2026/01/01'
    second = logs / '2026/01/02'
    for folder in (first, second):
        folder.mkdir(parents=True, exist_ok=True)
    p = first / ('rollout-2026-01-01T00-00-00-' + thread + '.jsonl')
    q = second / ('rollout-2026-01-02T00-00-00-' + thread + '_' + CHILD + '.jsonl')
    opening = [header(), *rows(thread, 1)] + ([completed(1)] if count else [])
    raw = h.encode(opening)
    p.write_bytes(raw + h.encode([completed(2 if count else 1)], len(opening)))
    base = dict(thread_id=thread, end_ordinal_exclusive=len(opening), end_byte_offset=len(raw))
    q.write_bytes(h.encode([header(history_base=base), *[completed(n) for n in range(2, count + 1)],
                            *rows(thread, 2)], len(opening)))
    return p, q


class Counted(unittest.TestCase):
    def cli(self, script, *args, data=None, ok=True):
        p = subprocess.run([sys.executable, '-I', '-B', str(script), *args, '--project', '.'],
                           cwd=self.root, input=json.dumps(data), capture_output=True, text=True)
        self.assertNotIn('Traceback', p.stderr)
        self.assertEqual(p.returncode, 0 if ok else 2, (args, p.stdout[-900:], p.stderr))
        return p.stdout

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.logs = self.root / 'synthetic'
        self.scripts = self.root / '.agents/skills/codex-commander/scripts'
        self.cli(HERE / 'commander.py', 'install', '--apply')
        self.cli(self.scripts / 'workspace.py', 'init', '--apply')
        self.state = self.root / '.commander'
        settings = self.state / 'settings.json'
        settings.write_text(json.dumps(dict(json.loads(settings.read_bytes()), persistent_mode=True)))
        self.instance = json.loads((self.state / 'identity.json').read_bytes())['instance']
        self.req = 0
        self.paths, self.proofs = {}, {}
        self.version = 'v1'
        self.ops('mode', enabled=True, user_request=True)
        for r in ROLES:
            self.ops('register', r, role=r, number=1, thread=name(r, 1), generation=r+'-001',
                     history_verified=True, locked=r in ('CTRL', 'QA', 'REV'))
        self.index()

    def index(self):
        self.idx = h.material(self.state, self.instance,
                              new=dict(task='R1', version=self.version, evidence='record-'+self.version))

    def reg(self):
        p = self.state / 'control.json'
        return json.loads(p.read_bytes()) if p.exists() else {'revision': 0}

    def command(self, op, seat='CTRL', **kw):
        role = seat
        self.req += 1
        doc = self.reg()
        actor = doc.get('seats', {}).get(role, {})
        d = dict(action=op, request='req-'+str(self.req), root=str(self.root), instance=self.instance,
                 revision=doc['revision'], seat=role, task='R1', version=self.version,
                 approval='approval-'+self.version, identity_verified=True, authority_verified=True,
                 authorized=True, thread=actor.get('thread'), generation=actor.get('generation'))
        if role in self.proofs:
            d.update(self.proofs[role])
        if role != 'CTRL' and 'CTRL' in self.proofs:
            d['controller'] = self.proofs['CTRL']
        d.update(kw)
        return d

    def send(self, d, apply=True, ok=True):
        args = ['control'] + (['--apply'] if apply else [])
        return json.loads(self.cli(self.scripts / 'checks.py', *args, data=d, ok=ok))

    def ops(self, op, r='CTRL', apply=True, ok=True, **kw):
        return self.send(self.command(op, r, **kw), apply, ok)

    def log(self, r, gen, n=0):
        t = name(r, gen)
        self.paths[t] = make(self.root, self.logs, t, n)
        return self.proof(r, gen, n)

    def usage(self, r, gen, turn=2, phase='complete', ok=True):
        t = name(r, gen)
        p, q = self.paths[t] if t in self.paths else sorted(self.logs.glob('*/*/*/*'+t+'*.jsonl'))
        opts = dict(context=dict(log_root=str(self.logs), turn_id='turn-'+str(turn), phase=phase))
        return json.loads(self.cli(self.scripts / 'checks.py', 'usage', '--role',
                                   'controller' if r == 'CTRL' else r, '--thread', t,
                                   '--policy', str(p), str(q), data=opts, ok=ok))

    def proof(self, r, gen, n=0, turn=2, phase='complete'):
        t = name(r, gen)
        out = self.usage(r, gen, turn, phase)
        self.assertEqual(out['compactions'], n)
        self.assertIsNone(out['percent'])
        self.assertIsNone(out['tip'])
        self.assertFalse(out['usage_verified'])
        policy = dict(history_verified=True, can_compact=True)
        if n:
            policy['recovery'] = dict(dict.fromkeys(QUESTIONS, True), risk='normal', thread=t,
                                      window_id=WIN[n], task='R1', version=self.version,
                                      generation='%s-%03d' % (r, gen))
        return dict(thread=t, generation='%s-%03d' % (r, gen), context=out['context'],
                    identity_verified=True, authority_verified=True, latest_verified=True, policy=policy)

    def move_args(self, r, old, new):
        return dict(handoff='move-'+new['generation'], approval='appoint-'+new['generation'],
                    next_owner=new['thread'], receiver_authorized=True, origin=old, receiver=new,
                    checks=dict.fromkeys(QUESTIONS, True), references={q: 'ref-'+q for q in QUESTIONS},
                    reason='continuity', pending=[], inflight_checked=True, rollback='hold', boundaries='local',
                    independent=True, implementers=[name('FE', 2), name('BE', 2)], evidence='signed',
                    index=self.idx, indexes_verified=True, stopped=True, readback=True)

    def step(self, r, args, op, apply=True, ok=True):
        actor = args['origin' if op in ('stop', 'yield') else 'receiver']
        return self.ops(op, r, apply, ok, **dict(args, thread=actor['thread'], generation=actor['generation']))

    def test_days_activity_and_stale_snapshot(self):
        r = 'CTRL'
        t = name(r, 2)
        self.paths[t] = make(self.root, self.logs, t, 0)
        self.usage(r, 2, 1, ok=False)
        u = self.usage(r, 2)
        self.assertEqual((u['segments'], u['compactions'], u['missing_usage']), (2, 0, 2))
        append(self.paths[t][1], *rows(t, 3)[:1])
        self.usage(r, 2, ok=False)
        self.assertEqual(self.usage(r, 2, 3, 'active')['compactions'], 0)
        self.usage(r, 2, 3, ok=False)
        append(self.paths[t][1], *rows(t, 3)[1:])
        self.usage(r, 2, 3, 'active', ok=False)
        new = self.proof(r, 2, turn=3)
        args = self.move_args(r, self.log(r, 1, 8), new)
        self.assertTrue(self.step(r, args, 'stop', False)['ready'])
        append(self.paths[t][1], completed(1), *rows(t, 4))
        self.step(r, args, 'stop', ok=False)
        self.assertFalse(self.reg()['transfers'])
        args['receiver'] = self.proof(r, 2, 1, 4)
        no = deepcopy(args)
        no['receiver']['policy'].pop('recovery')
        self.step(r, no, 'stop', False, False)
        self.step(r, args, 'stop')
        self.assertEqual(self.reg()['floors'][t]['windows'], WIN[:2])

    def test_conflict_and_incomplete_inventory(self):
        r = 'PM'
        t = name(r, 2)
        p, q = make(self.root, self.logs, t, 0)
        append(q, completed(1), *pair(t, 9, 0))
        self.usage(r, 2, ok=False)
        self.paths[t] = (p, q)
        other = make(self.root, self.logs, name('FE', 2), 0)
        other[1].write_bytes(other[1].read_bytes()[:-1])
        self.usage('FE', 2, ok=False)

    def test_end_of_quota_during_transition(self):
        for i, r in enumerate(ROLES):
            with self.subTest(role=r):
                old = self.log(r, 1, 8 if r == 'CTRL' else 0)
                new = self.log(r, 2)
                args = self.move_args(r, old, new)
                split = [3, 1, 2, 4, 3, 4, 2][i]
                for op in STEPS[:split]:
                    self.step(r, args, op)
                t = new['thread']
                n = CAP[r] + (i % 2)
                append(self.paths[t][1], *[completed(k+1) for k in range(n)], *rows(t, 3))
                args['receiver'] = self.proof(r, 2, n, 3)
                self.step(r, args, STEPS[split], ok=False)
                before = self.reg()
                self.assertNotEqual(before['seats'][r]['status'], 'active')
                fresh = self.log(r, 3)
                retry = dict(args, previous_proof=args['receiver'], receiver=fresh,
                             next_owner=fresh['thread'], generation=fresh['generation'], thread=fresh['thread'])
                d = self.command('replace_exhausted', r, **retry)
                plan = self.send(d, False)
                self.send(d, ok=False)
                self.assertEqual(self.reg(), before)
                d.update(transaction=plan['transaction'], user_request=True,
                         reassignment_approval='explicit-'+r)
                res = self.send(d)
                self.assertFalse(res['eligible'])
                self.assertTrue(self.send(d)['replay'])
                self.assertNotEqual(self.reg()['seats'][r]['status'], 'active')
                retry['receiver'] = fresh
                for op in STEPS[2 if split < 3 else 3:]:
                    self.step(r, retry, op)
                self.assertEqual(self.reg()['seats'][r]['thread'], fresh['thread'])
                self.assertEqual(self.reg()['seats'][r]['status'], 'active')
                self.assertFalse(self.reg()['grants'])

    def start(self, chosen):
        for r in chosen:
            origin = self.log(r, 1, 8 if r == 'CTRL' else 0)
            new = self.log(r, 2)
            args = self.move_args(r, origin, new)
            pre = self.command('preflight', r, **args)
            self.assertTrue(self.send(pre, False)['formal_stop_ready'])
            if r == 'CTRL':
                ext = self.cli(HERE / 'commander.py', 'preflight', data=pre)
                self.assertTrue(json.loads(ext)['formal_stop_ready'])
            for op in STEPS:
                self.step(r, args, op)
            self.proofs[r] = new

    def grant(self, r, operation, target, **kw):
        d = dict(operation=operation, target=target, environment='local',
                 grant='g-%s-%s-%s-%s' % (r, operation, self.version, self.req))
        self.ops('grant', to=r, recipient=self.proofs[r], **d, **kw)
        return d

    def job(self, r, test=None):
        unit = test['case'] if test else r+'-task'
        d = dict(operation='dispatch', environment='local', grant='dispatch-'+r+self.version,
                 target=r, unit=unit, recipient=self.proofs[r])
        self.ops('grant', to='CTRL', **d)
        fields = dict(test=test, build_evidence='verified-build') if test else {}
        j = self.ops('dispatch', **d, **fields)['job']
        self.ops('accept', r, job=j, **self.grant(r, 'accept', unit), **fields)
        return j

    def begin_write(self, r, target, body):
        path = self.root / target
        base = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else 'absent'
        change = dict(before=base, after=hashlib.sha256(body).hexdigest())
        d = self.grant(r, 'write', target, change=change)
        call = self.command('write', r, **d)
        self.assertTrue(self.send(call)['applied'])
        self.assertTrue(self.send(call)['replay'])
        return d['grant']

    def test_interrupted_file_and_fresh_authorization(self):
        self.start(['CTRL', 'BE'])
        path = 'backend/note'
        self.job('BE')
        g = self.begin_write('BE', path, b'after')
        finish = dict(write=g, stopped=True, evidence='readback')
        self.ops('finish', 'BE', ok=False, **finish)
        target = self.root / path
        target.parent.mkdir()
        target.write_bytes(b'unexpected')
        self.ops('finish', 'BE', ok=False, **finish)
        self.ops('finish', 'BE', ok=False, cancelled=True, **finish)
        target.write_bytes(b'after')
        self.ops('finish', 'BE', **finish)
        self.ops('finish', 'BE', ok=False, **finish)
        g = self.begin_write('BE', 'backend/cancel', b'after')
        self.ops('finish', 'BE', cancelled=True, **dict(finish, write=g))
        self.assertEqual(self.reg()['writes'][g]['state'], 'cancelled')
        change = dict(before='absent', after=hashlib.sha256(b'next').hexdigest())
        params = self.grant('BE', 'write', 'backend/delayed', change=change)
        t = name('CTRL', 2)
        append(self.paths[t][1], completed(1), *rows(t, 3))
        self.ops('write', 'BE', ok=False, **params)
        self.proofs['CTRL'] = self.proof('CTRL', 2, 1, 3)
        self.ops('write', 'BE', ok=False, **params)
        self.ops('revoke', **params)
        self.assertFalse(self.reg()['grants'][params['grant']]['active'])

    def test_installed_continuous_work(self):
        self.start(ROLES)
        for cycle in (1, 2, 3):
            self.version = ver = 'v'+str(cycle)
            if cycle == 3:
                for r in ROLES:
                    n = CAP[r]
                    t = name(r, 2)
                    last = 1 if n > 1 else 0
                    append(self.paths[t][1], *[completed(k) for k in range(last+1, n+1)], *rows(t, 5))
                    origin = self.proof(r, 2, n, 5)
                    self.proofs[r] = origin
                    new = self.log(r, 3)
                    self.version = 'v2'
                    args = self.move_args(r, origin, new)
                    for op in STEPS:
                        self.step(r, args, op)
                    self.proofs[r] = new
                    self.version = ver
            if cycle == 2:
                for r in ROLES:
                    t = name(r, 2)
                    n = int(CAP[r] > 1)
                    append(self.paths[t][1], *([completed(1)] if n else []), *rows(t, 4))
                    self.proofs[r] = self.proof(r, 2, n, 4)
            for r in ('PM', 'FE', 'BE', 'REV', 'OPS'):
                j = self.job(r)
                if r in ('PM', 'FE', 'BE'):
                    path = dict(FE='frontend/demo', BE='backend/demo', PM='.commander/product/demo')[r]
                    body = (r+'/'+ver).encode()
                    key = self.begin_write(r, path, body)
                    dest = self.root / path
                    dest.parent.mkdir(exist_ok=True)
                    dest.write_bytes(body)
                    self.ops('finish', r, write=key, stopped=True, evidence=hashlib.sha256(body).hexdigest())
                self.ops('finish', r, job=j, stopped=True, evidence='stopped-'+r)
            actors = {k: v['thread'] for k, v in self.proofs.items()}
            can = frozen()
            can.update(pm=True, controller=actors['CTRL'], implementers=[actors['FE'], actors['BE']],
                       version=ver, source='src-'+ver, driver='drv-'+ver, artifact='art-'+ver)
            can['receipts'].append(dict(can['receipts'][0], role='PM', case='PM', method='accept'))
            for row in can['receipts']:
                r = row['role']
                row.update(actor=actors[r], reviewer=actors['CTRL'], version=ver, source=can['source'],
                           driver=can['driver'], driver_end=can['driver'], artifact=can['artifact'],
                           evidence='case-'+r+ver, builds=[dict(ready=True, version=ver, artifact=can['artifact'])])
            can['tests']['screen'] = spec_for(can['receipts'][0])
            self.ops('freeze', candidate={k: v for k, v in can.items() if k != 'receipts'}, evidence='scope')
            j = self.job('QA', can['receipts'][0])
            for row in can['receipts']:
                r = row['role']
                self.ops('sign', r, receipt=row, **self.grant(r, 'sign', row['case']),
                         **(dict(job=j) if r == 'QA' else {}))
            if cycle > 1:
                self.ops('close', accepted=True, indexes_verified=True, index=self.idx, ok=False)
                self.index()
            self.ops('close', accepted=True, indexes_verified=True, index=self.idx)
            d = self.reg()
            self.assertEqual(len(d['closed']), cycle)
            self.assertEqual(len(d['jobs']), 6*cycle)
            self.assertEqual(len(d['writes']), 3*cycle)
            self.assertEqual(sum(len(x['signed']) for x in d['candidates'].values()), 3*cycle)
            self.assertTrue(all(t['phase'] == 'complete' for t in d['transfers'].values()))
            self.assertEqual(len(d['locks']), 3)
            self.assertFalse(any(g['active'] for g in d['grants'].values()))
            self.assertFalse(d['operations'])
        self.assertEqual(len(d['transfers']), 14)

    def test_current_scope_omissions_and_old_lock(self):
        r = 'BE'
        old, new = self.log(r, 1), self.log(r, 2)
        args = self.move_args(r, old, new)
        p, q = self.paths[name(r, 2)]
        opts = dict(context=dict(log_root=str(self.logs), turn_id='turn-2', phase='complete'))
        self.cli(self.scripts / 'checks.py', 'usage', '--role', r, '--thread', name(r, 2),
                 '--policy', str(p), data=opts, ok=False)
        for field in ('latest_verified', 'authority_verified', 'identity_verified'):
            bad = deepcopy(args)
            bad['receiver'][field] = False
            self.step(r, bad, 'stop', False, False)
        for field in ('can_compact', 'history_verified'):
            bad = deepcopy(args)
            bad['receiver']['policy'][field] = False
            self.step(r, bad, 'stop', False, False)
        self.step(r, dict(args, high_risk=True), 'stop', False, False)
        bad = deepcopy(args)
        bad['origin']['thread'] = name('REV', 1)
        self.step(r, bad, 'stop', False, False)
        append(self.paths[old['thread']][1], *rows(old['thread'], 3))
        self.step(r, args, 'stop', False, False)
        args['origin'] = self.proof(r, 1, turn=3)
        self.step(r, args, 'stop')
        original = self.reg()
        retry = dict(args, receiver=self.log(r, 3), generation=r+'-003', thread=name(r, 3),
                     previous_proof=new, next_owner=name(r, 3))
        self.ops('replace_exhausted', r, False, False, **retry)
        self.assertEqual(original, self.reg())
        q.write_bytes(q.read_bytes().replace(b'synthetic-2', b'synthetic-9'))
        self.step(r, args, 'receive', False, False)

    def test_unused_grant_at_limit_and_external_boundary(self):
        self.start(['CTRL', 'BE'])
        self.ops('grant', ok=False, to='BE', operation='deploy', environment='local',
                 grant='denied', target='demo', recipient=self.proofs['BE'])
        grant = self.grant('BE', 'write', 'backend/test',
                           change=dict(before='absent', after=hashlib.sha256(b'result').hexdigest()))
        t = name('CTRL', 2)
        append(self.paths[t][1], *[completed(i) for i in range(1, 5)], *rows(t, 3))
        self.proofs['CTRL'] = self.proof('CTRL', 2, 4, 3)
        self.ops('write', 'BE', ok=False, **grant)
        self.ops('revoke', ok=False, **grant)
        d = self.command('revoke', **grant, user_request=True, unused_verified=True,
                         withdrawal_approval='withdraw-independently', evidence='no write started')
        self.send(dict(d, target='backend/else'), False, False)
        self.send(d)
        self.assertIn(t, self.reg()['locks'])
        self.assertFalse(self.reg()['grants'][grant['grant']]['active'])
        self.ops('write', 'BE', ok=False, **grant)

    def test_memory_append_and_recovery(self):
        from unittest.mock import patch
        from control import execute
        self.start(['CTRL', 'PM'])
        self.job('PM')
        # Quiesce the only open task. Recreate a stale single pointer.
        job = next(iter(self.reg()['jobs']))
        self.ops('finish', 'PM', job=job, stopped=True, evidence='finished')
        target = self.state / 'memory/CTRL.md'
        target.write_bytes(b'prior decision\n' + h.marker(self.instance, dict(task='old', version='v0', evidence='old')))
        d = self.command('maintain_memory_index', owner_verified=True, history_verified=True,
                         source_verified=True, evidence='record-v1', pending=[], inflight_checked=True)
        plan = self.send(d, False)
        d.update(user_request=True, maintenance_approval='owner-review', transaction=plan['transaction'])
        with patch('pointer_tx.write_one', side_effect=OSError('simulated interruption')), self.assertRaises(OSError):
            execute(self.root, self.instance, d, True)
        t = name('CTRL', 2)
        append(self.paths[t][1], *[completed(i) for i in range(1, 5)], *rows(t, 3))
        self.send(d, ok=False)
        proof = self.proof('CTRL', 2, 4, 3)
        fresh = {k: proof[k] for k in ('context', 'policy', 'latest_verified')}
        fresh['overlimit'] = True
        d['resume_proof'] = fresh
        renewal = self.send(d, False)
        self.send(d, ok=False)
        fresh.update(approval='separate-resume', transaction=renewal['overlimit_transaction'])
        self.assertTrue(self.send(d)['verified'])
        self.assertIn(t, self.reg()['locks'])
        self.assertTrue(target.read_bytes().startswith(b'prior decision'))
        self.assertTrue(self.send(d)['replay'])

    def test_multiple_callers_one_receipt_and_no_missing_day(self):
        import concurrent.futures
        from threading import Barrier
        r = 'CTRL'
        origin, new = self.log(r, 1, 8), self.log(r, 2)
        p, q = self.paths[new['thread']]
        day = dict(context=dict(log_root=str(p.parent), phase='complete', turn_id='turn-1'))
        self.cli(self.scripts / 'checks.py', 'usage', '--role', 'controller', '--thread', new['thread'],
                 '--policy', str(p), data=day, ok=False)
        args = self.move_args(r, origin, new)
        for op in STEPS:
            actor = origin if op in ('stop', 'yield') else new
            d = self.command(op, r, **dict(args, thread=actor['thread'], generation=actor['generation']))
            gate = Barrier(2)

            def contend():
                proc = subprocess.Popen([sys.executable, '-I', '-B', self.scripts / 'checks.py',
                                         'control', '--project', '.', '--apply'], cwd=self.root,
                                        text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                gate.wait(timeout=30)
                output, _ = proc.communicate(json.dumps(d), timeout=45)
                result = json.loads(output)
                if proc.returncode:
                    self.assertIn('目录互斥', result['reason'])
                return result

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                contenders = [pool.submit(contend) for _ in range(2)]
                self.assertEqual(sum(f.result().get('applied') is True for f in contenders), 1)
            self.assertEqual(self.reg()['revision'], d['revision']+1)
            self.assertTrue(self.send(d)['replay'])

    def test_unknown_capacity_alert_and_proof_isolation(self):
        self.start(['CTRL', 'BE'])
        t = name('CTRL', 2)
        raw = rows(t, 3)
        raw[1]['payload']['info']['last_token_usage']['total_tokens'] = 211000
        append(self.paths[t][1], *raw)
        status = self.usage('CTRL', 2, 3)
        self.assertEqual(status['capacity_advice'], 'unverified_high')
        self.assertFalse(status['usage_verified'])
        self.assertIsNone(status['percent'])
        self.assertFalse(status['lock'])
        request = self.proof('CTRL', 2, turn=3)
        self.proofs['CTRL'] = request
        self.ops('grant', to='BE', operation='accept', target='BE-case', environment='local',
                 grant='reversible', recipient=self.proofs['BE'], apply=False)
        self.ops('grant', to='BE', operation='accept', target='BE-case', environment='local',
                 grant='reversible', recipient=self.proofs['BE'], high_risk=True, ok=False, apply=False)
        append(self.paths[t][1], event('compacted', status='pending'))
        self.usage('CTRL', 2, 3, ok=False)
        append(self.paths[t][1], event('compacted', status='failed'))
        self.assertEqual(self.usage('CTRL', 2, 3)['compactions'], 0)

    def test_repaired_index_then_repeated_exhaustion(self):
        r = 'CTRL'
        args = self.move_args(r, self.log(r, 1, 8), self.log(r, 2))
        h.material(self.state, self.instance, stale=True, new=self.idx['authoritative'])
        fix = self.command('repair_indexes', owner_verified=True, **args)
        preview = self.send(fix, False)
        fix.update(transaction=preview['transaction'], user_request=True, maintenance_approval='fix-index')
        self.assertTrue(self.send(fix)['verified'])
        for op in STEPS[:3]:
            self.step(r, args, op)
        original = self.reg()['transfers'][args['handoff']]['appointment']
        for gen in (2, 3):
            t = name(r, gen)
            append(self.paths[t][1], *[completed(k) for k in (1, 2, 3)], *rows(t, 3))
            prior = self.proof(r, gen, 3, 3)
            new = self.log(r, gen+1)
            args.update(receiver=new, next_owner=new['thread'], previous_proof=prior)
            request = self.command('replace_exhausted', thread=new['thread'], generation=new['generation'], **args)
            with self.subTest(invalid_receipt=gen):
                self.send(dict(request, evidence=''), False, False)
            with self.subTest(no_authority=gen):
                self.send(dict(request, authority_verified=False), False, False)
            plan = self.send(request, False)
            request.update(transaction=plan['transaction'], user_request=True,
                           reassignment_approval='replace-'+str(gen))
            self.assertEqual(self.send(request)['phase'], 'released')
            self.step(r, args, 'take')
        self.step(r, args, 'confirm')
        reg = self.reg()
        self.assertEqual(reg['seats'][r]['thread'], name(r, 4))
        self.assertEqual(set(reg['retired']), {name(r, 2), name(r, 3)})
        repair, = (row for row in reg['history'] if row['action'] == 'repair_indexes')
        self.assertEqual(repair['plan']['binding'], original)

    def test_writer_exclusion_before_bootstrap_snapshot(self):
        from manage import exclusive
        source = self.state / 'controller-state.md'
        moved = self.state / 'in-transit'
        d = self.command('bootstrap_indexes')
        original = h.tree(self.state)
        with exclusive(self.root):
            source.rename(moved)
            try:
                result = self.send(d, ok=False)
                self.assertIn('目录互斥', result['reason'])
            finally:
                moved.rename(source)
        self.assertEqual(h.tree(self.state), original)
        self.assertNotIn('目录互斥', self.send(d, ok=False)['reason'])
        self.assertEqual(h.tree(self.state), original)
