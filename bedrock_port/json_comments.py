"""Mask Bedrock source line comments without changing JSON strings or positions."""
from io import StringIO
import re


_OUTSIDE = re.compile(r'"|//')
_IN_STRING = re.compile(r'["\\]')
_LINE_END = re.compile(r'[\r\n]')


def mask_line_comments(text):
    masked = StringIO()
    start = cursor = 0
    while token := _OUTSIDE.search(text, cursor):
        cursor = token.end()
        if token[0] == '"':
            while edge := _IN_STRING.search(text, cursor):
                cursor = edge.end()
                if edge[0] == '"':
                    break
                cursor += 1  # Protect the escaped character; JSON validates the escape.
            else:
                break  # Leave the unterminated string intact for the JSON decoder.
        else:
            end = _LINE_END.search(text, cursor)
            cursor = end.start() if end else len(text)
            masked.write(text[start:token.start()])
            masked.write(" " * (cursor - token.start()))
            start = cursor
    if start == 0:
        return text
    masked.write(text[start:])
    return masked.getvalue()
