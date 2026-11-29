#!/usr/bin/python3 -B
"""Host tests of Phone.silent() in journey.py: every sound setting is read before any is changed; a setup that fails
part-way (or whose publication is uncertain) never runs the test and puts back exactly the settings it touched, each
once, read back; the original failure is kept (KeyboardInterrupt and SystemExit too) and every restoration error is
said. In-memory setting transport: no phone, ssh, keys or screen. Run on the real journey.py and its mutants.

    python3 -B tools/acceptance/phone-journey/test_silent_restore.py
"""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import types
import unittest
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(path, label):
    spec = importlib.util.spec_from_file_location(label, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


MODULE = load(HERE / 'journey.py', 'journey_under_test')


def phone(module, absent=False):
    class FakePhone(module.Phone):
        def __init__(self):
            self.steps, self.operations, self.faults, self.mismatches = [], [], {}, {}
            self.snapshot_reads = self.setup_calls = self.restore_calls = self.verify_calls = 0
            self.state = {name: None if absent else ('640', ('original-' + name).encode(), '10100:1001')
                          for name in self.SOUNDS}
            self.baseline = copy.deepcopy(self.state)
            self.snapshot_fault = None

        def ssh(self, *args, **kwargs):
            raise AssertionError('transport forbidden')

        keys = screen = home = ssh

        def setting(self, name):
            if not self.setup_calls:
                self.snapshot_reads += 1
                self.operations.append(('snapshot', name))
                if self.snapshot_fault and self.snapshot_reads == self.snapshot_fault[0]:
                    raise self.snapshot_fault[1]
                return self.state[name]
            self.verify_calls += 1
            self.operations.append(('verify', name))
            if self.verify_calls in self.mismatches:
                return self.mismatches[self.verify_calls]
            return self.state[name]

        def setting_put(self, name, value):
            phase = 'restore' if value == self.baseline[name] else 'setup'
            if phase == 'setup':
                self.setup_calls += 1; serial = self.setup_calls
            else:
                self.restore_calls += 1; serial = self.restore_calls
            self.operations.append((phase, name, value))
            fault = self.faults.get((phase, serial))
            if fault and fault[0] == 'before':
                raise fault[1]
            self.state[name] = value
            if fault and fault[0] == 'after':
                raise fault[1]
    return FakePhone()


def exercise(p, body=None):
    called, error = False, None
    try:
        with p.silent():
            called = True
            if body:
                body(p)
    except BaseException as failed:
        error = failed
    return called, error


class QuietRestorationTests(unittest.TestCase):
    def assert_restored(self, p):
        self.assertEqual(p.state, p.baseline)
        self.assertEqual(p.restore_calls, p.setup_calls)
        names = [op[1] for op in p.operations if op[0] == 'restore']
        self.assertEqual(names, list(p.SOUNDS)[:p.setup_calls][::-1])
        self.assertEqual(len(set(names)), len(names))

    def test_01_healthy_preserves_exact_metadata(self):
        p = phone(MODULE)
        def body(current):
            for name, value in current.SOUNDS.items():
                self.assertEqual(current.state[name], ('640', value, '10100:1001'))
        called, error = exercise(p, body)
        self.assertTrue(called); self.assertIsNone(error); self.assert_restored(p)
        self.assertIn('back as they were', p.steps[-1])

    def test_02_absent_settings_are_removed(self):
        p = phone(MODULE, absent=True)
        called, error = exercise(p)
        self.assertTrue(called); self.assertIsNone(error); self.assert_restored(p)
        self.assertTrue(all(op[2] == ('600', p.SOUNDS[op[1]], None)
                            for op in p.operations if op[0] == 'setup'))

    def test_03_snapshot_failure_never_mutates(self):
        for n in range(1, 7):
            for kind in (MODULE.JourneyError, ValueError, KeyboardInterrupt):
                with self.subTest(n=n, kind=kind.__name__):
                    p = phone(MODULE); original = kind('snapshot refused'); p.snapshot_fault = n, original
                    called, error = exercise(p)
                    self.assertFalse(called); self.assertIs(error, original)
                    self.assertEqual(p.state, p.baseline); self.assertEqual(p.setup_calls, 0)
                    self.assertEqual(p.restore_calls, 0)

    def test_04_setup_nth_refusal_restores_attempted(self):
        for n in range(1, 7):
            with self.subTest(n=n):
                p = phone(MODULE); original = MODULE.JourneyError('setup refused')
                p.faults['setup', n] = 'before', original
                called, error = exercise(p)
                self.assertFalse(called); self.assertIs(error, original); self.assert_restored(p)
                self.assertEqual(p.setup_calls, n); self.assertEqual(error.silent_setup_outcome, 'failed')

    def test_05_setup_postpublication_uncertainty_compensated_once(self):
        for n in range(1, 7):
            for kind, status in ((MODULE.SettingUnconfirmed, 'unconfirmed'),
                                 (MODULE.SettingOutcomeUnknown, 'unknown')):
                with self.subTest(n=n, kind=kind.__name__):
                    p = phone(MODULE); original = kind('setup acknowledgement lost')
                    p.faults['setup', n] = 'after', original
                    called, error = exercise(p)
                    self.assertFalse(called); self.assertIs(error, original); self.assert_restored(p)
                    self.assertEqual(p.setup_calls, n); self.assertEqual(error.silent_setup_outcome, status)

    def test_06_body_exception_identity_and_cause_preserved(self):
        for kind in (MODULE.JourneyError, ValueError, KeyboardInterrupt, SystemExit):
            with self.subTest(kind=kind.__name__):
                p = phone(MODULE); original = kind('body stopped'); cause = OSError('original cause')
                original.__cause__ = cause
                def body(_): raise original
                called, error = exercise(p, body)
                self.assertTrue(called); self.assertIs(error, original)
                self.assertIs(error.__cause__, cause); self.assert_restored(p)
                self.assertFalse(any('back as they were' in s for s in p.steps))

    def test_07_restore_nth_refusal_does_not_stop_other_settings(self):
        for n in range(1, 7):
            with self.subTest(n=n):
                p = phone(MODULE); failure = MODULE.JourneyError('restore refused')
                p.faults['restore', n] = 'before', failure
                called, error = exercise(p)
                self.assertTrue(called); self.assertIsInstance(error, MODULE.JourneyError)
                self.assertEqual(p.restore_calls, 6); self.assertEqual(p.verify_calls, 5)
                self.assertEqual(error.silent_restore_errors, ((list(p.SOUNDS)[-n], failure),))
                for name, value in p.baseline.items():
                    if name != list(p.SOUNDS)[-n]: self.assertEqual(p.state[name], value)
                self.assertFalse(any('back as they were' in s for s in p.steps))

    def test_08_restore_uncertainty_never_retries_or_claims_confirmation(self):
        for n in range(1, 7):
            for kind in (MODULE.SettingUnconfirmed, MODULE.SettingOutcomeUnknown):
                with self.subTest(n=n, kind=kind.__name__):
                    p = phone(MODULE); failure = kind('restore acknowledgement lost')
                    p.faults['restore', n] = 'after', failure
                    called, error = exercise(p)
                    self.assertTrue(called); self.assertEqual(p.state, p.baseline)
                    self.assertEqual(p.restore_calls, 6); self.assertEqual(p.verify_calls, 5)
                    self.assertEqual(error.silent_restore_errors, ((list(p.SOUNDS)[-n], failure),))
                    self.assertFalse(any('back as they were' in s for s in p.steps))

    def test_09_restore_interrupt_kept_and_later_restores_attempted(self):
        for n in range(1, 7):
            for kind in (KeyboardInterrupt, SystemExit):
                with self.subTest(n=n, kind=kind.__name__):
                    p = phone(MODULE); original = kind('restore interrupted')
                    p.faults['restore', n] = 'before', original
                    called, error = exercise(p)
                    self.assertTrue(called); self.assertIs(error, original); self.assertEqual(p.restore_calls, 6)
                    self.assertEqual(error.silent_restore_errors, ((list(p.SOUNDS)[-n], original),))

    def test_10_original_and_every_restore_failure_are_retained(self):
        p = phone(MODULE); original = ValueError('body failed'); cause = OSError('original cause')
        original.__cause__ = cause
        failures = [MODULE.JourneyError('refused'), MODULE.SettingUnconfirmed('uncertain'), KeyboardInterrupt()]
        for n, error in zip((1, 3, 6), failures): p.faults['restore', n] = 'before', error
        def body(_): raise original
        called, error = exercise(p, body)
        self.assertTrue(called); self.assertIs(error, original); self.assertIs(error.__cause__, cause)
        self.assertEqual([e for _, e in error.silent_restore_errors], failures)
        self.assertEqual(p.restore_calls, 6)
        self.assertTrue(any('NOT PUT BACK' in note for note in error.__notes__))

    def test_11_restore_readback_checks_owner_mode_and_bytes(self):
        for field, value in ((0, '600'), (1, b'wrong'), (2, '0:0')):
            with self.subTest(field=field):
                p = phone(MODULE); wrong = list(p.baseline[list(p.SOUNDS)[-1]]); wrong[field] = value
                p.mismatches[1] = tuple(wrong)
                called, error = exercise(p)
                self.assertTrue(called); self.assertEqual(p.restore_calls, 6)
                self.assertEqual(len(error.silent_restore_errors), 1)
                self.assertFalse(any('back as they were' in s for s in p.steps))

    def test_12_setup_and_restore_failures_keep_both(self):
        p = phone(MODULE); original = MODULE.SettingOutcomeUnknown('unknown first setup')
        restore = MODULE.SettingUnconfirmed('unconfirmed compensation')
        p.faults['setup', 1] = 'after', original; p.faults['restore', 1] = 'after', restore
        called, error = exercise(p)
        self.assertFalse(called); self.assertIs(error, original)
        self.assertEqual(error.silent_setup_outcome, 'unknown')
        self.assertEqual(error.silent_restore_errors, ((list(p.SOUNDS)[0], restore),))
        self.assertEqual(p.setup_calls, 1); self.assertEqual(p.restore_calls, 1)


    def test_13_unexpected_setup_exception_and_interrupt(self):
        for n in range(1, 7):
            for kind in (ValueError, KeyboardInterrupt, SystemExit):
                for stage in ('before', 'after'):
                    with self.subTest(n=n, kind=kind.__name__, stage=stage):
                        p = phone(MODULE); original = kind('setup stopped')
                        p.faults['setup', n] = stage, original
                        called, error = exercise(p)
                        self.assertFalse(called); self.assertIs(error, original); self.assert_restored(p)
                        self.assertEqual(error.silent_setup_outcome, 'unknown')

    def test_14_timeout_during_first_setup_does_not_run_body(self):
        p = phone(MODULE); original = subprocess.TimeoutExpired('private fixture', 1)
        p.faults['setup', 1] = 'after', original
        called, error = exercise(p)
        self.assertFalse(called); self.assertIs(error, original); self.assert_restored(p)
        self.assertEqual(error.silent_setup_outcome, 'unknown')

    def test_15_every_snapshot_precedes_every_mutation(self):
        p = phone(MODULE); called, error = exercise(p)
        self.assertTrue(called); self.assertIsNone(error)
        self.assertEqual([op[0] for op in p.operations[:6]], ['snapshot'] * 6)
        self.assertEqual(p.snapshot_reads, 6)



def run(module, names=None):
    global MODULE
    MODULE = module
    names = names or unittest.defaultTestLoader.getTestCaseNames(QuietRestorationTests)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(
        unittest.TestSuite(QuietRestorationTests(name) for name in names))
    return result


class Mutants(unittest.TestCase):
    """Each rule taken out of a copy of journey.py must make the groups above fail on an assertion."""

    def test_each_rule_taken_out_fails_an_assertion(self):
        source = (HERE / 'journey.py').read_text()
        mutants = {
            'attempt_recorded_after_publish': (
            '                attempted.append(name)                 # before publication can become uncertain\n', '',
            '                self.setting_put(name, quiet)\n',
            '                self.setting_put(name, quiet)\n                attempted.append(name)\n'),
            'stop_after_first_restore_error': ('                errors.append((name, failed))\n',
                                           '                errors.append((name, failed))\n                break\n'),
            'only_catch_journey_error': ('except BaseException as failed:', 'except JourneyError as failed:'),
            'owner_dropped_during_setup': ('quiet = (held[name][0], value, held[name][2])',
                                       'quiet = (held[name][0], value)'),
            'no_readback_verification': ('if self.setting(name) != held[name]:', 'if False:'),
            'restore_unattempted_settings': ('for name in reversed(attempted):', 'for name in reversed(held):'),
            'lose_original_exception': ('            raise problem\n', '            raise JourneyError("lost original")\n'),
    }
        live = MODULE
        try:
            for name, edits in mutants.items():
                with self.subTest(mutant=name):
                    changed = source
                    for before, after in zip(edits[::2], edits[1::2]):
                        self.assertIn(before, changed, name)
                        changed = changed.replace(before, after)
                    module = types.ModuleType('quiet_mutant_' + name)
                    module.__file__ = str(HERE / 'journey.py')
                    exec(compile(changed, module.__file__, 'exec'), module.__dict__)
                    result = run(module)
                    self.assertFalse(result.wasSuccessful(), name)
                    self.assertGreater(len(result.failures), 0, name)
        finally:
            run(live, [])


if __name__ == '__main__':
    unittest.main()
