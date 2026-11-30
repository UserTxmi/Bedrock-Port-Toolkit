"""Source boundaries and call evidence for bounded startup helper expansion."""
from dataclasses import dataclass

from .script_analysis import _Structure
from .script_patterns import _Mismatch
from .script_tokens import Span


_MAX_DEPTH = 32  # Bound nested helper expansion independently of alias provenance.


@dataclass(frozen=True)
class _HelperCall:
    name: str
    definition_span: Span
    call_span: Span


@dataclass
class _HelperFailure(_Mismatch):
    helper: str
    definition_span: Span
    call_span: Span | None


@dataclass(frozen=True)
class _Definition:
    parameters: tuple[str, ...]
    body: int
    end: int
    span: Span


class _Helpers:
    """A module-scoped set of plain declarations; never treat a definition as a call."""

    def __init__(self, matcher):
        self.structure = _Structure(matcher.tokens)
        self.definitions = {}
        self.called = set()

    def is_startup(self, m, system):
        """Leave the legacy named startup declaration to its parameter grammar."""
        next_token = self.structure.text
        closing = self.structure.closing
        params_end = closing.get(m.index + 2)
        end = closing.get(params_end + 1) if params_end is not None else None
        if end is None:
            return True  # Use the existing malformed declaration diagnostic.
        following = tuple(next_token(end + i) for i in range(1, 11))
        return following == (system, '.', 'beforeEvents', '.', 'startup', '.', 'subscribe', '(',
                             next_token(m.index + 1), ')')

    def declare(self, m, bindings):
        start = m.index
        m.exact('function')
        if m.peek() in bindings:
            m.fail('A helper may not shadow a tracked module binding.', 'shadowed-binding')
        name = m.binding()
        m.exact('(')
        parameters = {}
        if m.peek() != ')':
            while True:
                index = m.index
                parameter = m.binding()
                if parameter in parameters:
                    raise _Mismatch('shadowed-binding', 'A helper may not declare a parameter twice.', m.span(index))
                parameters[parameter] = None
                if not m.accept(','):
                    break
        m.exact(')')
        body = m.index
        m.exact('{')
        m.index = self.structure.closing[body] + 1
        self.definitions[name] = _Definition(tuple(parameters), body, m.index, m.span(start))
        return name

    def enter(self, m, name, chain, conditional):
        definition = self.definitions[name]
        # Include the full statement where that boundary is explicit, even if
        # an argument later fails the value grammar.
        end = self.structure.closing.get(m.index + 1, m.index) + 1
        if self.structure.text(end) == ';':
            end += 1
        first, last = m.tokens[m.index].span, m.tokens[end - 1].span
        call = _HelperCall(name, definition.span, Span(first.start, last.end, first.line, first.column))
        if conditional:
            raise self.failure(call, 'conditional-registration-helper', 'Helper execution is conditional.')
        if any(step.name == name for step in chain):
            raise self.failure(call, 'recursive-registration-helper', 'Recursive helper execution is not proven.')
        if name in self.called:
            raise self.failure(call, 'repeated-registration-helper', 'Helper has multiple startup call sites.')
        if len(chain) >= _MAX_DEPTH:
            raise self.failure(call, 'registration-helper-depth-limit', 'Helper calls exceed the supported depth.')
        self.called.add(name)
        return definition, call

    @staticmethod
    def failure(call, code, message, span=None):
        return _HelperFailure(code, message, span or call.call_span, call.name, call.definition_span, call.call_span)

    def finish(self):
        for name, definition in self.definitions.items():
            if name not in self.called:
                raise _HelperFailure('unproven-registration-helper-execution', 'Helper has no proven startup call.',
                                     definition.span, name, definition.span, None)
