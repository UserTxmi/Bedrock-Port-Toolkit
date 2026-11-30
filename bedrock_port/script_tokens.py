"""Bounded lexical input for static inventory and closed-pattern matchers.

Not a JS parser. A complete scan means only that this scanner reached EOF with
balanced delimiters. A positive recognizer must additionally match every token,
check literal semantics, and reject syntax/context it cannot prove (including
line-sensitive productions such as automatic semicolon insertion).
"""
from dataclasses import dataclass
import re
from typing import Literal

# Bound inventory of bundled scripts as well as small authored modules.
MAX_SOURCE_CHARS = 1536 * 1024
MAX_TOKENS = 327_680
MAX_NESTING = 128

TokenKind = Literal['identifier', 'number', 'string', 'template', 'template-head',
                    'template-middle', 'template-tail', 'regex', 'punctuation']


@dataclass(frozen=True, slots=True)
class Span:
    """Half-open Python text offsets; start line and column are one-based."""

    start: int
    end: int
    line: int
    column: int


@dataclass(frozen=True, slots=True)
class Token:
    kind: TokenKind
    text: str
    span: Span

    @property
    def plain_string(self) -> str | None:
        """Return only an unescaped quoted literal's text; never guess escape semantics."""
        if self.kind == 'string' and '\\' not in self.text:
            return self.text[1:-1]
        return None


@dataclass(frozen=True, slots=True)
class ScanDiagnostic:
    code: str
    message: str
    span: Span


@dataclass(frozen=True, slots=True)
class ScriptScan:
    tokens: tuple[Token, ...]
    diagnostics: tuple[ScanDiagnostic, ...]

    @property
    def complete(self) -> bool:
        return not self.diagnostics


_LINE = '\r\n\u2028\u2029'
_BREAK = re.compile(r'\r\n|[\r\n\u2028\u2029]')
_SPACE = re.compile(r'[\t\v\f \r\n\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+')
_ID = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*')
_FLAGS = re.compile(r'[A-Za-z0-9_$]*')
_DEC = r'[0-9](?:_?[0-9])*'
_NUMBER = re.compile(
    rf'0[xX][0-9a-fA-F](?:_?[0-9a-fA-F])*n?|0[bB][01](?:_?[01])*n?|0[oO][0-7](?:_?[0-7])*n?'
    rf'|{_DEC}n|(?:{_DEC}(?:\.(?:{_DEC})?)?|\.{_DEC})(?:[eE][+-]?{_DEC})?'
)
_OPERATORS = (
    '>>>= **= <<= >>= &&= ||= ??= === !== >>> ... == != <= >= => ++ -- && || ?? '
    '+= -= *= %= &= |= ^= << >> ** = + - * % & | ^ ! ~ < > ? : ,'
).split()
_PUNCTUATION = re.compile('|'.join(map(re.escape, _OPERATORS + ['{', '}', '[', ']', '(', ')', ';', '.'])))
_REGEX_AFTER_OPERATOR = frozenset(_OPERATORS) - {'++', '--', '...'}
_REGEX_AFTER_WORD = frozenset('return throw case delete void typeof new in instanceof yield await else do'.split())
_AMBIGUOUS_WORD = frozenset('break continue debugger of'.split())
_CONTROL_HEAD = frozenset('if for while with switch catch await'.split())
_PAIRS = {'(': ')', '[': ']', '{': '}'}


def _expression_paren(tokens: list[Token]) -> bool:
    if not tokens:
        return False
    prev = tokens[-1]
    if prev.kind == 'identifier':
        # `for await (...)` is a control head, while `obj.if(...)` is a
        # call. A function/method parameter list cannot legally precede slash.
        return prev.text not in _CONTROL_HEAD or len(tokens) > 1 and tokens[-2].text in {'.', '?.'}
    # A bracketed member call or grouping in an operand position cannot be
    # a control head. Keep unsupported positions (e.g. after `}`) ambiguous.
    return (prev.kind in {'template-head', 'template-middle'} or
            prev.kind == 'punctuation' and (prev.text in _REGEX_AFTER_OPERATOR or
                                           prev.text in {'(', '[', ']', '/', '/='}))


def _slash_goal(tokens: list[Token], crossed_line: bool,
                closed_expression: bool) -> Literal['regex', 'division', 'ambiguous']:
    if not tokens:
        return 'regex'
    prev = tokens[-1]
    if prev.kind == 'identifier':
        # A property named "return" is an expression end, not a keyword.
        property_name = len(tokens) > 1 and tokens[-2].text in {'.', '?.'}
        if not property_name and (prev.text in _REGEX_AFTER_WORD or (
                prev.text == 'default' and len(tokens) > 1 and tokens[-2].text == 'export')):
            return 'regex'
        if not property_name and prev.text in _AMBIGUOUS_WORD:
            return 'ambiguous'
    if prev.kind in {'template-head', 'template-middle'}:
        return 'regex'
    if prev.kind == 'punctuation':
        if prev.text in _REGEX_AFTER_OPERATOR or prev.text in {'(', '[', '{', ';', '/', '/='}:
            return 'regex'
        if prev.text != ']' and not (prev.text == ')' and closed_expression):
            return 'ambiguous'
    # ASI can change the lexical goal after e.g. a declaration or module specifier.
    return 'ambiguous' if crossed_line else 'division'


def _quoted(source: str, start: int, quote: str) -> tuple[int, bool, str | None]:
    cursor = start + 1
    while cursor < len(source):
        char = source[cursor]
        if char == quote:
            return cursor + 1, False, None
        if char == '\\':
            cursor += 3 if source.startswith('\r\n', cursor + 1) else 2
            continue
        if quote == '`':
            if source.startswith('${', cursor):
                return cursor + 2, True, None
        elif char in _LINE:
            break
        cursor += 1
    return min(cursor, len(source)), False, 'unterminated-template' if quote == '`' else 'unterminated-string'


def _regex(source: str, start: int) -> tuple[int, bool]:
    cursor = start + 1
    in_class = False
    nested_class = False
    while cursor < len(source):
        char = source[cursor]
        if char in _LINE:
            break
        if char == '\\':
            if cursor + 1 == len(source) or source[cursor + 1] in _LINE:
                break
            cursor += 2
            continue
        if char == '[':
            nested_class |= in_class
            in_class = True
        elif char == ']':
            in_class = False
        elif char == '/' and not in_class:
            flags = _FLAGS.match(source, cursor + 1)
            # In ordinary classes an inner '[' is literal. Set mode can nest
            # classes, but requires escaping '/' inside them, so an unescaped
            # slash cannot be a later v-mode match with this slash in a set.
            return flags.end(), not (nested_class and 'v' in flags.group())
        cursor += 1
    return cursor, False


def scan_script(source: str) -> ScriptScan:
    """Scan a JS subset; stop at the first lexical, delimiter or budget uncertainty.

    Comments are trivia. Strings, regex literals and the raw parts of templates
    stay opaque; substitution expressions are ordinary visible tokens between
    template chunks. A failed scan exposes only a prefix for inventory use.
    """
    tokens: list[Token] = []
    # Opening spelling, span, and (only for '(') whether this is an expression.
    delimiters: list[tuple[str, Span, bool]] = []
    cursor = line_start = 0
    line = token_end_line = 1
    closed_expression = False

    def failed(code: str, message: str, span: Span) -> ScriptScan:
        return ScriptScan(tuple(tokens), (ScanDiagnostic(code, message, span),))

    def here(end: int) -> Span:
        return Span(cursor, end, line, cursor - line_start + 1)

    def advance(end: int) -> None:
        nonlocal cursor, line, line_start
        for br in _BREAK.finditer(source, cursor, end):
            line += 1
            line_start = br.end()
        cursor = end

    if len(source) > MAX_SOURCE_CHARS:
        return failed('source-limit', f'Script exceeds {MAX_SOURCE_CHARS} characters; analyze a smaller source file.', here(0))
    while cursor < len(source):
        char = source[cursor]
        if space := _SPACE.match(source, cursor):
            advance(space.end())
            continue
        if source.startswith('//', cursor):
            br = _BREAK.search(source, cursor + 2)
            advance(br.end() if br else len(source))
            continue
        if source.startswith('/*', cursor):
            close = source.find('*/', cursor + 2)
            if close == -1:
                return failed('unterminated-comment', 'Close the block comment before analyzing this script.', here(len(source)))
            advance(close + 2)
            continue
        html_open = source.startswith('<!--', cursor)
        if html_open or (source.startswith('-->', cursor) and (not tokens or line != token_end_line)):
            return failed('unsupported-html-comment', 'Replace legacy HTML comment syntax with a JavaScript comment.',
                          here(cursor + (4 if html_open else 3)))
        if len(tokens) == MAX_TOKENS:
            return failed('token-limit', f'Script exceeds {MAX_TOKENS} tokens; split or review it manually.', here(cursor + 1))
        kind: TokenKind = 'punctuation'
        continuing = char == '}' and bool(delimiters) and delimiters[-1][0] == '${'
        if char in "'\"`" or continuing:
            end, substitution, error = _quoted(source, cursor, '`' if continuing else char)
            if error:
                return failed(error, 'Close the literal before analyzing this script.', here(end))
            if continuing:
                delimiters.pop()
                kind = 'template-middle' if substitution else 'template-tail'
            elif char == '`':
                kind = 'template-head' if substitution else 'template'
            else:
                kind = 'string'
        elif char == '/':
            goal = _slash_goal(tokens, line != token_end_line, closed_expression)
            if goal == 'ambiguous':
                return failed('ambiguous-slash', 'Review this slash manually; it may start a regex or a division.', here(cursor + 1))
            if goal == 'regex':
                kind = 'regex'
                end, closed = _regex(source, cursor)
                if not closed:
                    return failed('unterminated-regex', 'Review the regex delimiter or unsupported nested character class.', here(end))
            else:
                end = cursor + (2 if source.startswith('/=', cursor) else 1)
        elif ident := _ID.match(source, cursor):
            kind, end = 'identifier', ident.end()
        elif number := _NUMBER.match(source, cursor):
            kind, end = 'number', number.end()
            if _FLAGS.match(source, end).end() != end:
                return failed('unsupported-number', 'Review the unsupported numeric literal.', here(end + 1))
        elif source.startswith('?.', cursor) and not (cursor + 2 < len(source) and '0' <= source[cursor + 2] <= '9'):
            end = cursor + 2
        elif punctuation := _PUNCTUATION.match(source, cursor):
            end = punctuation.end()
        else:
            return failed('unsupported-character', 'Review the unsupported character or escaped identifier.', here(cursor + 1))
        token = Token(kind, source[cursor:end], here(end))
        closed_expression = False
        if kind in {'template-head', 'template-middle'} or (kind == 'punctuation' and token.text in _PAIRS):
            if len(delimiters) == MAX_NESTING:
                return failed('nesting-limit', f'Delimiter nesting exceeds {MAX_NESTING}; simplify or review manually.', token.span)
        if kind == 'punctuation':
            if token.text in _PAIRS:
                delimiters.append((token.text, token.span, token.text == '(' and _expression_paren(tokens)))
            elif token.text in ')]}':
                if not delimiters or _PAIRS.get(delimiters[-1][0]) != token.text:
                    return failed('delimiter-mismatch', 'Check this closing delimiter and its opening delimiter.', token.span)
                _, _, closed_expression = delimiters.pop()
        tokens.append(token)
        advance(end)
        token_end_line = line
        if kind in {'template-head', 'template-middle'}:
            delimiters.append(('${', Span(end - 2, end, line, end - line_start - 1), False))
    if delimiters:
        return failed('unclosed-delimiter', 'Close this opening delimiter before matching the script.', delimiters[-1][1])
    return ScriptScan(tuple(tokens), ())
