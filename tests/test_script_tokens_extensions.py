import unittest

from bedrock_port.script_tokens import MAX_NESTING, MAX_TOKENS, Span, scan_script


class ScriptTokenExtensionTests(unittest.TestCase):
    def test_nested_templates_expose_code_with_exact_spans(self):
        head = '`opaque \\${hidden()}\r\n${'
        source = head + 'fn(`nested ${/[}/]/.test(x)}`)} middle ${y / 2}\u2028tail`; after();'
        scan = scan_script(source)
        self.assertEqual(scan.diagnostics, ())
        self.assertEqual([(t.kind, t.text) for t in scan.tokens if t.kind.startswith('template')], [
            ('template-head', head), ('template-head', '`nested ${'), ('template-tail', '}`'),
            ('template-middle', '} middle ${'), ('template-tail', '}\u2028tail`'),
        ])
        self.assertNotIn('hidden', [t.text for t in scan.tokens])
        self.assertEqual([t.text for t in scan.tokens if t.kind == 'regex'], ['/[}/]/'])
        for t in scan.tokens:
            self.assertEqual(source[t.span.start:t.span.end], t.text)
        fn = next(t for t in scan.tokens if t.text == 'fn')
        self.assertEqual(fn.span, Span(len(head), len(head) + 2, 2, 3))
        after = next(t for t in scan.tokens if t.text == 'after')
        self.assertEqual((after.span.line, after.span.column), (3, 8))

    def test_bad_template_reports_first_gap_without_resuming(self):
        for source, code, marker in [
            ('`start ${\r\nfn(]} end`; after();', 'delimiter-mismatch', ']'),
            ('`start ${\u2028if (x) /x/} end`; after();', 'ambiguous-slash', '/'),
            ('`start ${\nfn()}', 'unterminated-template', '}'),
            ('`start ${\nfn()', 'unclosed-delimiter', '${'),
        ]:
            with self.subTest(code=code):
                scan = scan_script(source)
                diagnostic, = scan.diagnostics
                self.assertEqual((diagnostic.code, diagnostic.span.start), (code, source.index(marker)))
                self.assertNotIn('after', [t.text for t in scan.tokens])

    def test_nested_templates_share_token_and_depth_budgets(self):
        def nested(count):
            return '`x${' * count + '1' + '}`' * count

        self.assertTrue(scan_script(nested(MAX_NESTING)).complete)
        self.assertEqual([d.code for d in scan_script(nested(MAX_NESTING + 1)).diagnostics], ['nesting-limit'])
        crowded = scan_script('`x${' + ';' * MAX_TOKENS + '}`')
        self.assertEqual((len(crowded.tokens), [d.code for d in crowded.diagnostics]), (MAX_TOKENS, ['token-limit']))

    def test_slash_after_unambiguous_call_or_grouping_is_division(self):
        scan = scan_script('return task(...args) / divisor; result = obj.if(f()) /= divisor; '
                           'const n = (base ?? 1) / 2; table["round"]((n - 1) / 2);')
        self.assertEqual(scan.diagnostics, ())
        self.assertEqual([(t.kind, t.text) for t in scan.tokens if '/' in t.text], [
            ('punctuation', '/'), ('punctuation', '/='), ('punctuation', '/'), ('punctuation', '/'),
        ])
        for source in ('if (ready) /x/;', 'for await (x of values) /x/;', 'task()\n/x/g;'):
            with self.subTest(source=source):
                self.assertEqual([d.code for d in scan_script(source).diagnostics], ['ambiguous-slash'])

    def test_flat_regex_class_can_contain_a_literal_open_bracket(self):
        regex = r'/[.+?$()|[\]\\]/g'
        scan = scan_script(f'const escaped = {regex}; after();')
        self.assertEqual(scan.diagnostics, ())
        self.assertEqual([(t.kind, t.text) for t in scan.tokens if t.kind == 'regex'], [('regex', regex)])
        unsupported = scan_script(r'const re = /[[a]--[b]]/v; after();')
        self.assertEqual([d.code for d in unsupported.diagnostics], ['unterminated-regex'])
        self.assertNotIn('after', [t.text for t in unsupported.tokens])