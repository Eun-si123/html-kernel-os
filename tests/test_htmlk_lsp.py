"""LSP 3.x true stdio protocol tests, not an in-process mock of the server."""
from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys
import unittest

from compiler.diagnostics import check, describe
from scripts.htmlk_explain import CATALOG, catalog_document, explain_document, resolve
from scripts.htmlk_fmt import format_source
from scripts.htmlk_lsp import (document_range, recv_message, send_message,
                              utf16_column, utf16_index)

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT/'scripts/htmlk_lsp.py'
GOOD = (ROOT/'examples/human-agent-program.html').read_text(encoding='utf-8')
URI = 'file:///demo/my-hello.html'
UNFORMATTED = '<program><main><!--😀-->  <print value="1"/><halt/></main></program>'
EXPLAIN_URI = 'file:///demo/explain.html'


def request(method, params=None, identifier=None):
    data = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        data['params'] = params
    if identifier is not None:
        data['id'] = identifier
    return data


def run_server(messages, *, timeout=9):
    input_stream = io.BytesIO()
    for message in messages:
        send_message(input_stream, message)
    done = subprocess.run([sys.executable, str(SERVER)], input=input_stream.getvalue(),
                          capture_output=True, timeout=timeout, cwd=ROOT)
    frames, output = [], io.BytesIO(done.stdout)
    while True:
        frame = recv_message(output)
        if frame is None:
            break
        frames.append(frame)
    return done, frames


def apply_edit(text, edit):
    """Apply one TextEdit with LSP UTF-16 columns, exactly as an editor does."""
    lines = text.split('\n')

    def absolute(position):
        line = position['line']
        base = sum(len(part) + 1 for part in lines[:line])
        return base + utf16_index(lines[line], position['character'])

    start = absolute(edit['range']['start'])
    end = absolute(edit['range']['end'])
    return text[:start] + edit['newText'] + text[end:]


def diagnostics_of(frames):
    return [f['params'] for f in frames
            if f.get('method') == 'textDocument/publishDiagnostics']


class HtmlkLspTests(unittest.TestCase):
    def test_initialize_open_valid_completion_hover_change_diagnostics_and_shutdown(self):
        bad = GOOD.replace('<print value="4294967296"/>', '<prnit value="4294967296"/>')
        assert bad != GOOD
        messages = [
            request('initialize', {'initializationOptions': {'target': 'user'}}, 1),
            request('initialized'),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'languageId': 'htmlk', 'text': GOOD}}),
            request('workspace/executeCommand', {'command': 'htmlk.describe'}, 2),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 2},
                                             'contentChanges': [{'text': bad}]}),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 1},
                                             'contentChanges': [{'text': GOOD}]}),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 3},
                                             'contentChanges': [{'text': GOOD}]}),
            request('textDocument/didClose', {'textDocument': {'uri': URI}}),
            request('shutdown', identifier=3),
            request('exit'),
        ]
        done, frames = run_server(messages)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, b'')
        self.assertEqual([f['id'] for f in frames if 'id' in f], [1, 2, 3])
        init = frames[0]['result']
        self.assertEqual(init['capabilities']['positionEncoding'], 'utf-16')
        self.assertEqual(init['capabilities']['textDocumentSync']['change'], 1)
        self.assertEqual(frames[2]['result'], describe())
        published = [f['params'] for f in frames if f.get('method') == 'textDocument/publishDiagnostics']
        self.assertEqual([p['version'] for p in published], [1, 2, 3, None])
        self.assertEqual(published[0]['diagnostics'], [])
        error, = published[1]['diagnostics']
        self.assertEqual(error['code'], 'HK101_TAG')
        self.assertIn('Did you mean <print>?', error['message'])
        self.assertEqual(error['range']['start']['line'], bad.splitlines().index(
            next(line for line in bad.splitlines() if '<prnit ' in line)))
        self.assertEqual(published[2]['diagnostics'], [])
        self.assertEqual(published[3]['diagnostics'], [])
        self.assertIsNone(frames[-1]['result'])

    def test_real_completion_is_derived_from_canonical_tags_and_attributes(self):
        content = '<program>\n  <main>\n    <pr\n    <let n\n  </main>\n</program>'
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': content}}),
            request('textDocument/completion', {'textDocument': {'uri': URI},
                                                'position': {'line': 2, 'character': 7}}, 2),
            request('textDocument/completion', {'textDocument': {'uri': URI},
                                                'position': {'line': 3, 'character': 10}}, 3),
            request('shutdown', identifier=4),
            request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        tags = next(f['result'] for f in frames if f.get('id') == 2)
        self.assertEqual([f['label'] for f in tags], ['print', 'program'])
        self.assertEqual(tags[0]['textEdit']['newText'], 'print')
        self.assertEqual(tags[0]['textEdit']['range']['start']['character'], 5)
        attributes = next(f['result'] for f in frames if f.get('id') == 3)
        self.assertEqual([a['label'] for a in attributes], ['name'])
        self.assertEqual(attributes[0]['textEdit']['newText'], 'name=""')
        self.assertEqual(set(a['label'] for a in attributes), {'name'})

    def test_root_alias_hover_diagnostics_and_target_switch_are_canonical(self):
        source = '<program><main><print value="1"/><halt/></main></program>'
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'user'}}, 1),
            request('textDocument/didOpen', {'textDocument': {'uri': URI, 'version': 1, 'text': source}}),
            request('textDocument/hover', {'textDocument': {'uri': URI},
                                           'position': {'line': 0, 'character': 3}}, 2),
            request('workspace/didChangeConfiguration', {'settings': {'htmlk': {'target': 'kernel'}}}),
            request('textDocument/didClose', {'textDocument': {'uri': URI}}),
            request('shutdown', identifier=3), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        hover = next(f['result'] for f in frames if f.get('id') == 2)
        self.assertIn('<program>', hover['contents']['value'])
        publications = [f['params'] for f in frames if f.get('method')=='textDocument/publishDiagnostics']
        self.assertEqual([len(p['diagnostics']) for p in publications], [0, 1, 0])
        self.assertIn('for Linux or Ring3 user apps', publications[1]['diagnostics'][0]['message'])

    def test_utf16_column_is_correct_after_astral_unicode(self):
        text = '<program><main><!-- 😀 --><prnit/><halt/></main></program>'
        problem, = check(text, target='linux', file=URI)['diagnostics']
        self.assertGreater(problem['column'], 1)
        unicode_offset = problem['column'] - 1
        expected_utf16 = utf16_column(text, unicode_offset)
        self.assertEqual(expected_utf16, unicode_offset + 1)
        self.assertEqual(utf16_index(text, expected_utf16), unicode_offset)
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {'uri': URI, 'version': 1, 'text': text}}),
            request('shutdown', identifier=2), request('exit')])
        self.assertEqual(done.returncode, 0)
        got, = next(f['params']['diagnostics'] for f in frames
                    if f.get('method') == 'textDocument/publishDiagnostics')
        self.assertEqual(got['range']['start']['character'], expected_utf16)

    def test_document_wide_errors_are_labeled_not_falsely_positioned(self):
        source = '<program><main><halt/></main></program>'
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'user'}}, 1),
            request('textDocument/didOpen', {'textDocument': {'uri': URI, 'version': 1, 'text': source}}),
            request('shutdown', identifier=2), request('exit')])
        self.assertEqual(done.returncode, 0)
        got, = next(f['params']['diagnostics'] for f in frames
                    if f.get('method') == 'textDocument/publishDiagnostics')
        self.assertIn('precise source location unavailable', got['message'])
        self.assertEqual(got['range']['start'], {'line': 0, 'character': 0})

    def test_bounded_source_is_denied_before_retention_and_no_host_execution(self):
        text = 'a' * 131073
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {'uri': URI, 'version': 1, 'text': text}}),
            request('shutdown', identifier=2), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        got, = next(f['params']['diagnostics'] for f in frames
                    if f.get('method')=='textDocument/publishDiagnostics')
        self.assertEqual(got['code'], 'HK301_BOUNDS')
        self.assertIn('131072 UTF-8 bytes', got['message'])

    def test_attribute_completion_refuses_quoted_values_and_duplicate_names(self):
        content = '<program><main><let name="Hello world" ty'
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': content}}),
            request('textDocument/completion', {'textDocument': {'uri': URI},
                'position': {'line': 0, 'character': len(content)}}, 2),
            request('shutdown', identifier=3), request('exit')])
        self.assertEqual(done.returncode, 0)
        result = next(f['result'] for f in frames if f.get('id') == 2)
        self.assertEqual([f['label'] for f in result], ['type'])
        content2 = '<program><main><let name="Hi ty'
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': content2}}),
            request('textDocument/completion', {'textDocument': {'uri': URI},
                'position': {'line': 0, 'character': len(content2)}}, 2),
            request('shutdown', identifier=3), request('exit')])
        self.assertEqual(done.returncode, 0)
        self.assertEqual(next(f['result'] for f in frames if f.get('id') == 2), [])

    def test_invalid_initialize_target_is_rejected_before_compilation(self):
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'administrative'}}, 1),
            request('exit')])
        self.assertEqual(done.returncode, 1)
        self.assertEqual(frames[0]['error']['code'], -32602)

    def test_full_lsp_content_type_header_and_live_parser_roundtrip(self):
        body = json.dumps(request('initialize', identifier=1)).encode('utf-8')
        payload = (b'Content-Length: ' + str(len(body)).encode() + b'\r\n'
                   b'Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n' + body)
        payload += b'Content-Length: 48\r\n\r\n'
        # The malformed final message must not cause fabricated output or
        # bypass the length bound; the first valid initialization is preserved.
        done = subprocess.run([sys.executable, str(SERVER)], input=payload,
                              capture_output=True, timeout=6, cwd=ROOT)
        self.assertEqual(done.returncode, 1)
        responses = io.BytesIO(done.stdout)
        self.assertEqual(recv_message(responses)['id'], 1)
        self.assertIsNone(recv_message(responses))

    def test_more_than_sixteen_docs_returns_explicit_bounded_diagnostic(self):
        msgs = [request('initialize', identifier=1)]
        for i in range(17):
            msgs.append(request('textDocument/didOpen', {'textDocument': {
                'uri': f'file:///demo/file-{i}.html', 'version': 1,
                'text': '<program><main><print>hello</print><halt/></main></program>'}}))
        msgs.extend([request('shutdown', identifier=2), request('exit')])
        done, frames = run_server(msgs)
        self.assertEqual(done.returncode, 0)
        published = [f['params'] for f in frames if f.get('method') == 'textDocument/publishDiagnostics']
        self.assertEqual(len(published), 17)
        last, = published[-1]['diagnostics']
        self.assertEqual(last['code'], 'HK900_PROTOCOL')
        self.assertIn('document limit reached', last['message'])
        self.assertEqual(last['source'], 'htmlk-lsp')

    def test_incremental_edit_mismatch_reports_error_but_valid_sync_recovers(self):
        msgs = [request('initialize', identifier=1),
                request('textDocument/didOpen', {'textDocument': {
                    'uri': URI, 'version': 1, 'text': GOOD}}),
                request('textDocument/didChange', {'textDocument': {
                    'uri': URI, 'version': 2},
                    'contentChanges': [{'range': {'start': {}}, 'text': 'no'}]}),
                request('textDocument/didChange', {'textDocument': {
                    'uri': URI, 'version': 3},
                    'contentChanges': [{'text': GOOD}]}),
                request('shutdown', identifier=2), request('exit')]
        done, frames = run_server(msgs)
        self.assertEqual(done.returncode, 0)
        publications = [f['params'] for f in frames if f.get('method')=='textDocument/publishDiagnostics']
        self.assertEqual([p['version'] for p in publications], [1, 2, 3])
        self.assertEqual(publications[0]['diagnostics'], [])
        self.assertEqual(publications[1]['diagnostics'][0]['code'], 'HK900_PROTOCOL')
        self.assertEqual(publications[2]['diagnostics'], [])

    def test_invalid_protocol_bodies_or_framing_fail_closed(self):
        for raw in (b'Content-Length: 0\r\n\r\n',
                    b'Content-Length: 524289\r\n\r\n',
                    b'Content-Length: 2\r\n\r\n\xff\xfe',
                    b'Content-Length: 12\r\n\r\nshort'):
            with self.subTest(raw=raw[:35]):
                done = subprocess.run([sys.executable, str(SERVER)], input=raw,
                                      capture_output=True, timeout=5, cwd=ROOT)
                self.assertEqual(done.returncode, 1)
                self.assertFalse(done.stdout)

    def test_exit_requires_shutdown_and_unknown_methods_have_lsp_errors(self):
        done, frames = run_server([
            request('initialize', identifier=1),
            request('my/unsupportedMethod', identifier=2),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 1},
                                               'contentChanges': [{'range': {}, 'text': ''}]}, 3),
            request('exit')])
        self.assertEqual(done.returncode, 1)
        self.assertEqual(frames[1]['error']['code'], -32601)
        self.assertEqual(frames[2]['error']['code'], -32602)

    def test_formatting_returns_exact_utf16_full_document_edit(self):
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'linux'}}, 1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': UNFORMATTED}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI},
                'options': {'tabSize': 8, 'insertSpaces': False}}, 2),
            request('shutdown', identifier=3), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, b'')
        capabilities = frames[0]['result']['capabilities']
        self.assertTrue(capabilities['documentFormattingProvider'])
        self.assertEqual(capabilities['codeActionProvider'], {'codeActionKinds': ['quickfix']})
        self.assertEqual(capabilities['executeCommandProvider']['commands'],
                         ['htmlk.describe', 'htmlk.explain'])
        edit, = next(f['result'] for f in frames if f.get('id') == 2)
        canonical = format_source(UNFORMATTED, target='linux')
        self.assertTrue(canonical.changed)
        self.assertEqual(sorted(edit), ['newText', 'range'])
        self.assertEqual(edit['range'], document_range(UNFORMATTED))
        self.assertEqual(edit['range']['start'], {'line': 0, 'character': 0})
        # The whole one-line document is replaced, and its one astral character
        # proves the end column counts UTF-16 code units, not Python characters.
        self.assertEqual(edit['range']['end'],
                         {'line': 0, 'character': len(UNFORMATTED) + 1})
        self.assertEqual(edit['newText'], canonical.text)
        self.assertEqual(apply_edit(UNFORMATTED, edit), canonical.text)
        self.assertTrue(edit['newText'].endswith('\n'))
        self.assertFalse(format_source(edit['newText'], target='linux').changed)
        self.assertEqual(diagnostics_of(frames)[0]['diagnostics'], [])

    def test_formatting_of_a_canonical_document_is_an_explicit_noop(self):
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': GOOD}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI},
                                               'options': {'tabSize': 2, 'insertSpaces': True}}, 2),
            request('textDocument/formatting', {'textDocument': {
                'uri': 'file:///demo/never-opened.html'}}, 3),
            request('shutdown', identifier=4), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(next(f['result'] for f in frames if f.get('id') == 2), [])
        self.assertIsNone(next(f['result'] for f in frames if f.get('id') == 3))

    def test_formatting_fails_closed_on_invalid_or_uncompilable_source(self):
        bad = GOOD.replace('<print value="4294967296"/>', '<prnit value="4294967296"/>')
        self.assertNotEqual(bad, GOOD)
        heavy = ('<program>\n  <main>\n'
                 '    <array name="a" type="u64" length="134217729"/>\n'
                 '    <print value="a[0]"/>\n    <halt/>\n  </main>\n</program>\n')
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'linux'}}, 1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': bad}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 2),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 2},
                                             'contentChanges': [{'text': heavy}]}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 3),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 3},
                                             'contentChanges': [{'text': GOOD}]}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 4),
            request('shutdown', identifier=5), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        results = {f['id']: f['result'] for f in frames if 'id' in f}
        self.assertIsNone(results[2])   # unparseable: never reformatted
        self.assertIsNone(results[3])   # parsable shape but HK301_BOUNDS on this target
        self.assertEqual(results[4], [])  # valid again: canonical, no edit needed
        self.assertEqual([p['version'] for p in diagnostics_of(frames)], [1, 2, 3])
        self.assertEqual([p['diagnostics'][0]['code'] for p in diagnostics_of(frames)[:2]],
                         ['HK101_TAG', 'HK301_BOUNDS'])

    def test_formatting_requires_the_active_target_to_accept_the_source(self):
        linux_only = ('<program><main><print newline="false">x</print>'
                      '<halt/></main></program>')
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'linux'}}, 1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': linux_only}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 2),
            request('workspace/didChangeConfiguration', {'settings': {'htmlk': {'target': 'user'}}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 3),
            request('workspace/didChangeConfiguration', {'settings': {'htmlk': {'target': 'linux'}}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 4),
            request('shutdown', identifier=5), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        results = {f['id']: f['result'] for f in frames if 'id' in f}
        edit, = results[2]
        self.assertEqual(apply_edit(linux_only, edit),
                         format_source(linux_only, target='linux').text)
        self.assertIsNone(results[3])   # Ring3 user rejects newline="false": fail closed
        self.assertEqual(results[4], results[2])
        self.assertEqual([p['diagnostics'][0]['code'] if p['diagnostics'] else None
                          for p in diagnostics_of(frames)], [None, 'HK211_TARGET', None])

    def test_htmlk_explain_request_catalog_and_execute_command(self):
        done, frames = run_server([
            request('initialize', identifier=1),
            request('htmlk.explain', {'code': 'HK101'}, 2),
            request('htmlk.explain', {'code': 'hk301_bounds'}, 3),
            request('htmlk.explain', {'list': True}, 4),
            request('htmlk.explain', {'code': 'HK999_NOPE'}, 5),
            request('htmlk.explain', {}, 6),
            request('workspace/executeCommand',
                    {'command': 'htmlk.explain', 'arguments': ['HK211']}, 7),
            request('workspace/executeCommand',
                    {'command': 'htmlk.explain', 'arguments': []}, 8),
            request('workspace/executeCommand',
                    {'command': 'htmlk.describe', 'arguments': ['HK101']}, 9),
            request('workspace/executeCommand',
                    {'command': 'workbench.action.terminal.runSelectedText'}, 10),
            request('shutdown', identifier=11), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        by_id = {f['id']: f for f in frames if 'id' in f}
        self.assertEqual(by_id[2]['result'], explain_document(resolve('HK101')))
        self.assertEqual(by_id[2]['result']['code'], 'HK101_TAG')
        self.assertTrue(by_id[2]['result']['explain']['fix'])
        self.assertEqual(by_id[3]['result'], explain_document(resolve('HK301_BOUNDS')))
        self.assertEqual(by_id[4]['result'], catalog_document())
        self.assertEqual(by_id[4]['result']['count'], len(CATALOG))
        self.assertEqual(by_id[5]['error']['code'], -32602)
        self.assertIn("unknown diagnostic code 'HK999_NOPE'", by_id[5]['error']['message'])
        self.assertIn('explain --list', by_id[5]['error']['message'])
        self.assertEqual(by_id[6]['error']['code'], -32602)
        self.assertIn('needs one diagnostic code', by_id[6]['error']['message'])
        self.assertEqual(by_id[7]['result'], explain_document(resolve('HK211')))
        for identifier in (8, 9, 10):
            self.assertEqual(by_id[identifier]['error']['code'], -32602)

    def test_code_action_explains_the_published_diagnostic_in_range(self):
        bad = GOOD.replace('<print value="4294967296"/>', '<prnit value="4294967296"/>')
        row = next(i for i, line in enumerate(bad.splitlines()) if '<prnit ' in line)
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'linux'}}, 1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': bad}}),
            request('textDocument/codeAction', {
                'textDocument': {'uri': URI},
                'range': {'start': {'line': 0, 'character': 0},
                          'end': {'line': 0, 'character': 10}},
                'context': {'diagnostics': []}}, 2),
            request('textDocument/codeAction', {
                'textDocument': {'uri': URI},
                'range': {'start': {'line': row, 'character': 0},
                          'end': {'line': row, 'character': 8}},
                'context': {'diagnostics': []}}, 3),
            request('textDocument/codeAction', {
                'textDocument': {'uri': 'file:///demo/never-opened.html'},
                'range': {'start': {'line': 0, 'character': 0},
                          'end': {'line': 0, 'character': 0}}}, 4),
            request('workspace/executeCommand',
                    {'command': 'htmlk.explain', 'arguments': ['HK101_TAG']}, 5),
            request('shutdown', identifier=6), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        by_id = {f['id']: f for f in frames if 'id' in f}
        self.assertEqual(by_id[2]['result'], [])
        action, = by_id[3]['result']
        self.assertEqual(action['kind'], 'quickfix')
        self.assertNotIn('edit', action)  # an action never rewrites HTMLK source
        self.assertIn('HK101_TAG', action['title'])
        self.assertEqual(action['diagnostics'][0]['code'], 'HK101_TAG')
        self.assertEqual(action['command']['command'], 'htmlk.explain')
        self.assertEqual(action['command']['arguments'], ['HK101_TAG'])
        self.assertEqual(by_id[4]['result'], [])
        self.assertEqual(by_id[5]['result'], explain_document(resolve('HK101_TAG')))

    def test_hover_on_a_diagnostic_line_shows_meaning_and_fix(self):
        bad = GOOD.replace('<print value="4294967296"/>', '<prnit value="4294967296"/>')
        row = next(i for i, line in enumerate(bad.splitlines()) if '<prnit ' in line)
        done, frames = run_server([
            request('initialize', {'initializationOptions': {'target': 'linux'}}, 1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': bad}}),
            request('textDocument/hover', {'textDocument': {'uri': URI},
                                           'position': {'line': row, 'character': 4}}, 2),
            request('textDocument/hover', {'textDocument': {'uri': URI},
                                           'position': {'line': 1, 'character': 4}}, 3),
            request('shutdown', identifier=4), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        by_id = {f['id']: f for f in frames if 'id' in f}
        explained = by_id[2]['result']['contents']['value']
        self.assertIn('HK101_TAG', explained)
        self.assertIn('**Fix:**', explained)
        self.assertIn('explain HK101_TAG', explained)
        self.assertLessEqual(len(explained), 1600)
        tag_hover = by_id[3]['result']['contents']['value']
        self.assertIn('`<program>`', tag_hover)
        self.assertNotIn('HK101_TAG', tag_hover)

    def test_formatting_uses_the_newest_document_and_ignores_stale_edits(self):
        first = '<program><main><print value="1"/><halt/></main></program>'
        second = ('<program>\n<main>\n<print value="2"/>\n<halt/>\n</main>\n'
                  '</program>\n')
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': first}}),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 2},
                                             'contentChanges': [{'text': second}]}),
            request('textDocument/didChange', {'textDocument': {'uri': URI, 'version': 1},
                                             'contentChanges': [{'text': first}]}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 2),
            request('shutdown', identifier=3), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([p['version'] for p in diagnostics_of(frames)], [1, 2])
        edit, = next(f['result'] for f in frames if f.get('id') == 2)
        canonical = format_source(second, target='linux').text
        self.assertEqual(edit['newText'], canonical)
        self.assertEqual(edit['range'], document_range(second))
        self.assertEqual(edit['range']['end'], {'line': 6, 'character': 0})
        self.assertEqual(apply_edit(second, edit), canonical)
        # The edit addresses the newest text; it does not fit the stale one.
        self.assertGreater(edit['range']['end']['line'], len(first.split('\n')) - 1)

    def test_formatting_and_code_actions_stay_bounded_for_an_oversize_document(self):
        done, frames = run_server([
            request('initialize', identifier=1),
            request('textDocument/didOpen', {'textDocument': {
                'uri': URI, 'version': 1, 'text': 'a' * 131073}}),
            request('textDocument/formatting', {'textDocument': {'uri': URI}}, 2),
            request('textDocument/codeAction', {
                'textDocument': {'uri': URI},
                'range': {'start': {'line': 0, 'character': 0},
                          'end': {'line': 0, 'character': 1}}}, 3),
            request('shutdown', identifier=4), request('exit')])
        self.assertEqual(done.returncode, 0, done.stderr)
        by_id = {f['id']: f for f in frames if 'id' in f}
        self.assertIsNone(by_id[2]['result'])
        action, = by_id[3]['result']
        self.assertEqual(action['command']['arguments'], ['HK301_BOUNDS'])


if __name__=='__main__':
    unittest.main()
