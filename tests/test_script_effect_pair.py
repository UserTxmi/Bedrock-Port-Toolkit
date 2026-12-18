"""The opt-in pair is narrow, ordered and never truncated to a one-effect artifact."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from bedrock_port.reader import InputError
from bedrock_port.script_callback import export_callback
from bedrock_port.script_native import _opcode, generate_mechanic
from bedrock_port.script_patterns import recognize_script
from tests.mechanic_probe import build
from tests import test_convert_consumption as standard
from tests.test_convert_consumption import CLASS, COMPONENT, ITEM


_A = 'eater.addEffect("minecraft:night_vision", 137, { amplifier: 1 });'
_B = 'eater.addEffect("speed", 149, { amplifier: 2 });'
_GATE = 'eater?.isValid && eater.typeId === "minecraft:player"'


class PairTests(unittest.TestCase):
    invoke = standard.OrdinaryConsumptionTests.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addon = self.root / 'addon'
        build(self.addon)
        self.script = self.addon / 'scripts' / 'main.js'
        self.original = self.script.read_text()
        self.assertEqual(self.original.count(_A), 1)
        self.assertEqual(self.original.count('eater?.isValid'), 1)

    def source(self, calls, guard=_GATE):
        return self.original.replace('eater?.isValid', guard).replace(_A, '\n'.join(calls))

    def test_both_orders_standalone_only_and_operand_provenance(self):
        for n, calls in enumerate(((_A, _B), (_B, _A))):
            with self.subTest(order=n):
                document = self.source(calls)
                self.script.write_text(document)
                out = self.root / f'generator-{n}'
                report = generate_mechanic(self.addon, out, ITEM, COMPONENT)
                self.assertEqual((report['generated_item'], report['runtime_validation']), (ITEM, 'not_run'))
                pattern = report['mechanic']
                self.assertEqual(pattern['guards'], [{'op': 'source_valid'}, {'op': 'source_is_player'}])
                self.assertEqual(pattern['action']['op'], 'source_add_status_effect_pair')
                operands = pattern['action']['actions']
                ids = ['minecraft:night_vision', 'minecraft:speed'][::1 if n == 0 else -1]
                self.assertEqual([row['effect'] for row in operands], ids)
                self.assertEqual([d['id'] for d in pattern['dependencies'] if d['kind'] == 'effect'], ids)
                for call, field in zip(calls, ('action_1', 'action_2')):
                    span = pattern['spans'][field]
                    self.assertEqual(document[span['start']:span['end']], call)
                java, = out.rglob('MechanicMod.java')
                code = java.read_text()
                constants = ['MobEffects.NIGHT_VISION, 137, 1', 'MobEffects.SPEED, 149, 2'][::1 if n == 0 else -1]
                positions = [code.index(needle) for needle in ('super.finishUsingItem(', 'instanceof ServerPlayer',
                                                                *constants, 'return remaining;')]
                self.assertEqual(positions, sorted(positions))
                self.assertEqual(code.count('player.addEffect('), 2)
                cb = self.root / f'callback-{n}'
                with self.assertRaisesRegex(InputError, 'standalone-only'):
                    export_callback(self.addon, cb, ITEM, COMPONENT)
                self.assertFalse(cb.exists())
                ordinary = self.root / f'ordinary-{n}'
                result = self.invoke('convert', self.addon, ordinary)
                self.assertEqual(result['emitted'], [])
                self.assertFalse((ordinary / CLASS).exists())

    def test_partial_or_ambiguous_body_is_not_a_proof(self):
        invalid = {
            'absent player guard': self.source((_A, _B), 'eater?.isValid'),
            'different player guard': self.source((_A, _B), _GATE.replace('===', '!==')),
            'wrong event': self.source((_A, _B)).replace('onConsume(', 'onUse('),
            'wrong entity type': self.source((_A, _B), _GATE.replace('minecraft:player', 'minecraft:pig')),
            'one effect with pair-only guard': self.source((_A,)),
            'same canonical effect': self.source((_A, _A.replace('minecraft:', ''))),
            'third action': self.source((_A, _B, _A)),
            'another receiver': self.source((_A, _B.replace('eater.', 'event.'))),
            'conditional second': self.source((_A, f'if (eater.isValid) {{ {_B} }}')),
            'side effect before second': self.source((_A, 'eater.addTag("extra");', _B)),
            'effect outside pair': self.source((_A, _B.replace('speed', 'slowness'))),
            'dynamic amplifier': self.source((_A, _B.replace('amplifier: 2', 'amplifier: eater.id'))),
            'unknown effect': self.source((_A, _B.replace('speed', 'future:magic'))),
            'invalid duration': self.source((_A, _B.replace('149', '0'))),
        }
        for label, src in invalid.items():
            with self.subTest(label=label):
                analysis = recognize_script('scripts/main.js', src)
                self.assertFalse(analysis['closed'])
                self.assertFalse(analysis['patterns'])
                self.assertTrue(analysis['diagnostics'])
        src = invalid['third action']
        self.script.write_text(src)
        for f in (generate_mechanic, export_callback):
            with self.assertRaises(InputError):
                f(self.addon, self.root / 'refused', ITEM, COMPONENT)
            self.assertFalse((self.root / 'refused').exists())
        self.assertEqual(self.invoke('convert', self.addon, self.root / 'ordinary')['emitted'], [])

    def test_revalidate_compound_ir_before_rendering_even_if_it_were_malformed(self):
        original, = recognize_script('main.js', self.source((_A, _B)))['patterns']
        invalid = [
            lambda p: p.update(action=[]),
            lambda p: p['action'].update(extra_action=True),
            lambda p: p['action']['actions'].pop(),
            lambda p: p['guards'].pop(),
            lambda p: p['action']['actions'][1].update(op='unknown'),
            lambda p: p['action']['actions'][1].update(duration_ticks=True),
            lambda p: p['action']['actions'][1].update(amplifier=-1),
            lambda p: p['action']['actions'][1].update(effect=['minecraft:speed']),
            lambda p: p['action']['actions'][1].update(other_write=True),
        ]
        for n, edit in enumerate(invalid):
            with self.subTest(case=n):
                damaged = deepcopy(original)
                edit(damaged)
                with self.assertRaises(InputError):
                    _opcode(damaged, allow_pair=True)

    def test_single_action_wire_format_and_optional_callback_still_single(self):
        analysis = recognize_script('scripts/main.js', self.original)
        pattern, = analysis['patterns']
        self.assertEqual(pattern['action'], {'op': 'source_add_status_effect', 'effect': 'minecraft:night_vision',
                                            'duration_ticks': 137, 'amplifier': 1, 'show_particles': None})
        self.assertNotIn('action_1', pattern['spans'])
        out = self.root / 'legacy'
        report = export_callback(self.addon, out, ITEM, COMPONENT)
        self.assertEqual(report['callback']['action'], pattern['action'])
        self.assertIn('Optional<Effect> evaluate(', (out / 'ConsumptionCallback.java').read_text())
