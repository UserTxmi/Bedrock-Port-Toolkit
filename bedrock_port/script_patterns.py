"""Recognize a closed token grammar for item consumption, never execute JS."""
from dataclasses import asdict, dataclass
import re
from typing import Literal, Never, TypedDict

from .script_tokens import Span, Token
_TAG = re.compile(r'[A-Za-z0-9_:.+-]{1,255}')
_UINT = re.compile(r'0|[1-9][0-9]{0,7}')
# Identity mappings only; a syntactically valid resource key is not evidence.
_EFFECTS = frozenset({
    'absorption', 'blindness', 'conduit_power', 'darkness', 'fire_resistance',
    'haste', 'health_boost', 'hunger', 'invisibility', 'jump_boost', 'levitation',
    'mining_fatigue', 'nausea', 'night_vision', 'poison', 'regeneration',
    'resistance', 'slow_falling', 'slowness', 'speed', 'strength',
    'water_breathing', 'weakness', 'wither',
})
_RESERVED = frozenset('await break case catch class const continue debugger default delete do else enum '
                      'eval export extends false finally for function if implements import in instanceof '
                      'interface let new null package private protected public return static super switch '
                      'this throw true try typeof var void while with yield arguments'.split())


class ValidGuard(TypedDict):
    op: Literal['source_valid']


class PlayerGuard(TypedDict):
    op: Literal['source_is_player']


class TagGuard(TypedDict):
    op: Literal['source_has_tag']
    tag: str


class EffectAction(TypedDict):
    op: Literal['source_add_status_effect']
    effect: str
    duration_ticks: int
    amplifier: int
    show_particles: bool | None


class EffectPair(TypedDict):
    op: Literal['source_add_status_effect_pair']
    actions: list[EffectAction]


# Pair only these distinct effects for the initial bounded, standalone prototype.
_PAIR_IDS = frozenset(('minecraft:night_vision', 'minecraft:speed'))


class Dependency(TypedDict):
    kind: Literal['registration', 'item_binding', 'effect', 'tag']
    id: str
    status: Literal['proven', 'unresolved']


@dataclass
class _ConsumePattern:
    component_id: str
    guards: list[ValidGuard | TagGuard | PlayerGuard]
    action: EffectAction | EffectPair
    dependencies: list[Dependency]
    spans: dict[str, Span]
    trigger: Literal['item_finished_consuming'] = 'item_finished_consuming'
    status: Literal['module-closed', 'local-partial'] = 'module-closed'


@dataclass
class _Mismatch(Exception):
    code: str
    message: str
    span: Span


class _Matcher:
    def __init__(self, tokens: tuple[Token, ...], eof: Span):
        self.tokens = tokens
        self.eof = eof
        self.index = 0

    def peek(self) -> str | None:
        return self.tokens[self.index].text if self.index < len(self.tokens) else None

    def span(self, start: int) -> Span:
        first = self.tokens[start].span
        return Span(first.start, self.tokens[self.index - 1].span.end, first.line, first.column)

    def fail(self, message: str, code: str = 'unsupported-consume-syntax') -> Never:
        span = self.tokens[self.index].span if self.peek() is not None else self.eof
        raise _Mismatch(code, message, span)

    def accept(self, value: str) -> bool:
        if self.peek() != value:
            return False
        self.index += 1
        return True

    def exact(self, *values: str) -> None:
        for value in values:
            if not self.accept(value):
                self.fail(f'Expected {value!r} in the supported item-consume grammar.')

    def binding(self) -> str:
        if self.peek() is not None:
            token = self.tokens[self.index]
            if token.kind == 'identifier' and token.text not in _RESERVED:
                self.index += 1
                return token.text
        self.fail('Expected a plain, non-reserved binding identifier.')

    def string(self) -> str:
        if self.peek() is not None:
            value = self.tokens[self.index].plain_string
            if value is not None:
                self.index += 1
                return value
        self.fail('Expected an unescaped string literal.')

    def uint(self) -> int:
        value = self.peek()
        if value is None or _UINT.fullmatch(value) is None:
            self.fail('Expected a bounded decimal integer literal.')
        self.index += 1
        return int(value)


def _effect(m: _Matcher, source: str) -> tuple[EffectAction, Span]:
    start = m.index
    m.exact(source, '.', 'addEffect', '(')
    effect = m.string().removeprefix('minecraft:')
    if effect not in _EFFECTS:
        m.fail('This effect has no proven vanilla mapping.', 'unmapped-effect')
    m.exact(',')
    duration = m.uint()
    if m.accept('*'):
        duration *= m.uint()
    if not 1 <= duration <= 20_000_000:
        m.fail('Effect duration must be in 1..20000000 ticks.', 'invalid-effect-duration')
    m.exact(',', '{', 'amplifier', ':')
    amplifier = m.uint()
    if amplifier > 255:
        m.fail('Effect amplifier must be in 0..255.', 'invalid-effect-amplifier')
    m.accept(',')
    m.exact('}', ')', ';')
    return {'op': 'source_add_status_effect', 'effect': f'minecraft:{effect}', 'duration_ticks': duration,
            'amplifier': amplifier, 'show_particles': None}, m.span(start)


def _tag(m: _Matcher, source: str) -> str:
    m.exact(source, '.', 'hasTag', '(')
    tag = m.string()
    if not _TAG.fullmatch(tag):
        m.fail('Tag is outside the supported literal syntax.', 'unsupported-tag')
    m.exact(')')
    return tag


def _guard_return(m: _Matcher) -> None:
    """After the condition, match exactly a bare return or its one-statement block."""
    m.exact(')')
    braced = m.accept('{')
    m.exact('return', ';')
    if braced:
        m.exact('}')


def _consume(m: _Matcher, component: str) -> _ConsumePattern:
    handler = m.index
    m.exact('onConsume', '(')
    event = m.binding()
    m.exact(')', '{', 'const')
    source = m.binding()
    if source == event:
        m.fail('Event and source must use distinct bindings.', 'shadowed-source')
    m.exact('=', event, '.', 'source', ';', 'if', '(')
    early_return = m.accept('!')
    m.exact(source, '?.', 'isValid')
    tag = None
    player_only = False
    if early_return:
        _guard_return(m)
        if m.accept('if'):
            m.exact('(', '!')
            tag = _tag(m, source)
            _guard_return(m)
    else:
        if m.accept('&&'):
            if [t.text for t in m.tokens[m.index:m.index + 3]] == [source, '.', 'typeId']:
                m.exact(source, '.', 'typeId', '===')
                if m.string() != 'minecraft:player':
                    m.fail('Expected the canonical player type.')
                player_only = True
            else:
                tag = _tag(m, source)
        m.exact(')', '{')
    first_index = m.index
    first, first_span = _effect(m, source)
    action: EffectAction | EffectPair = first
    spans = {'action': first_span}
    effects = [first]
    if player_only:
        # Require exactly two separate, unconditional statements on the guarded receiver.
        second, second_span = _effect(m, source)
        if {first['effect'], second['effect']} != _PAIR_IDS:
            m.fail('This ordered pair of effect identities is not supported.', 'unsupported-effect-pair')
        effects.append(second)
        action = {'op': 'source_add_status_effect_pair', 'actions': effects}
        spans = {'action': m.span(first_index), 'action_1': first_span, 'action_2': second_span}
    if not early_return:
        m.exact('}')
    m.exact('}')
    handler_span = m.span(handler)
    guards: list[ValidGuard | TagGuard | PlayerGuard] = [{'op': 'source_valid'}]
    if player_only:
        guards.append({'op': 'source_is_player'})
    dependencies: list[Dependency] = [
        {'kind': 'registration', 'id': component, 'status': 'proven'},
        {'kind': 'item_binding', 'id': component, 'status': 'unresolved'},
    ]
    for effect in effects:
        dependencies.append({'kind': 'effect', 'id': effect['effect'], 'status': 'proven'})
    if tag is not None:
        guards.append({'op': 'source_has_tag', 'tag': tag})
        dependencies.append({'kind': 'tag', 'id': tag, 'status': 'unresolved'})
    return _ConsumePattern(component, guards, action, dependencies, {'handler': handler_span, **spans})


def recognize_script(path: str, raw: str | bytes) -> dict:
    """Return ordered JSON IR for one module, not a pack-level translation proof.

    ``closed`` describes only the input module. A local-partial pattern accounts
    for a complete inline registration and branch, but another module could
    affect it. Neither result verifies a BP item binding, platform API version,
    other writers, or tag reachability. Spans use half-open decoded text offsets.
    """
    from .script_registration import _inspect_module

    module = _inspect_module(raw, registration_helpers=True)
    result = {'path': path, 'closed': False, 'patterns': [], 'diagnostics': []}
    if module.failure is not None:
        result['diagnostics'] = [asdict(module.failure)]
        return result
    seen, patterns = set(), []
    for site in module.sites:
        if site.conditional:
            problem = _Mismatch('conditional-registration', 'Startup registration is conditional.', site.span)
        elif site.component in seen:
            problem = _Mismatch('duplicate-registration', 'Component is registered more than once.', site.span)
        else:
            patterns.append(site.pattern)
            seen.add(site.component)
            continue
        result['diagnostics'] = [asdict(problem)]
        return result
    if not patterns:
        result['diagnostics'] = [asdict(_Mismatch('missing-registration', 'Expected a supported startup registration.', module.end))]
        return result
    diagnostics = [asdict(_Mismatch('unresolved-import', f'Side-effect import {name!r} is outside this module proof.', span))
                   for name, span in module.imports]
    for pattern in patterns:
        if diagnostics:
            pattern.status = 'local-partial'
    result.update(closed=not diagnostics, patterns=[asdict(p) for p in patterns], diagnostics=diagnostics)
    return result
