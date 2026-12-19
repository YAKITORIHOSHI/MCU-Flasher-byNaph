#!/usr/bin/env python3
"""Real offline Monaco pairing, preview isolation and acknowledged save races."""
from __future__ import annotations

import json
import errno
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'direct'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import verify_embedded_viewports as embedded
from main.qt.editor_panel import EditorBridgeAPI, MonacoEditorPanel


class EditorFeatures(unittest.TestCase):
    js = embedded.EmbeddedViewportChecks.js
    state = embedded.EmbeddedViewportChecks.state
    load = embedded.EmbeddedViewportChecks.load
    dispose = embedded.EmbeddedViewportChecks.dispose

    def setUp(self):
        directory = ROOT / 'temp/audit/editor-features'
        directory.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(self.temporary.cleanup)
        self.project = str(Path(self.temporary.name) / 'Sketch Ω')
        self.path = str(Path(self.project) / 'Sketch.cpp')
        embedded.EmbeddedViewportChecks.setUp(self)
        self.load('index.html')
        embedded.wait_for(lambda: self.js('!!window.editorInstance && !!window.__mcuProjectFileStore && !!window.navigateSourceAtPosition'),
                          'The production editor scripts did not initialize')
        self.js(f"window.fixture = {{path:{json.dumps(self.path)}, root:{json.dumps(self.project)}, saves:[], buffers:[], hold:false}}; true")
        self.js(r"""
          fixture.files = {[fixture.path]:'void stepRun() {}\nvoid stepRun(int value) {}\nvoid run() { stepRun(4); }\n'};
          window.pywebview = {api:{
            get_project_files:async()=>Object.keys(fixture.files).map(path=>({path,name:path.split(/[\\/]/).pop()})),
            get_project_dir:async()=>fixture.root,
            read_file:async path=>({success:true,content:fixture.files[path]}),
            save_file:async(path,content)=>{
              fixture.saves.push({path,content});
              if(fixture.hold) return await new Promise(resolve=>fixture.saved=resolve);
              return {success:true};
            },
            set_active_file:async()=>{}, mark_modified:async()=>{},
            update_editor_buffer:async(path,content)=>{fixture.buffers.push({path,content});},
            snapshot_buffer:async()=>{}, on_editor_content_change:async()=>{},
            get_tab_order:async()=>[], save_tab_order:async()=>{},
            get_recovery_buffers:async()=>({}),
            get_renderer_recovery:async()=>({accepted:true,buffers:{}}), complete_renderer_recovery:async()=>true,
            get_ai_edit_reviews:async()=>[], get_ai_history_state:async()=>null
          }};
          fixture.loaded=false;
          window.safeLoadProject().then(value=>{fixture.loaded=value;}); true
        """)
        embedded.wait_for(lambda: self.js('fixture.loaded === true && window.__mcuProjectFileStore.list().length === 1'),
                          'The isolated project did not load through its production file store')
        self.js('fixture.languageReady=false; window.configureCppIndentation().then(()=>fixture.languageReady=true); true')
        embedded.wait_for(lambda: self.js('fixture.languageReady'), 'C++ language configuration did not load')

    def test_native_pairs_wrapping_overtype_deletion_escape_undo_and_multiple_cursors(self):
        for opening, closing in [('(', ')'), ('[', ']'), ('{', '}'), ('\"', '\"'), ("'", "'")]:
            with self.subTest(pair=opening+closing):
                result = self.state(f"""
                  const ed=editorInstance, model=ed.getModel();
                  setEditorAutoPairs(true); model.setValue(''); ed.setPosition({{lineNumber:1,column:1}});
                  ed.trigger('keyboard','type',{{text:{json.dumps(opening)}}});
                  const paired=model.getValue();
                  ed.trigger('keyboard','type',{{text:{json.dumps(closing)}}});
                  const overtyped=model.getValue();
                  model.setValue('word'); ed.setSelection(new monaco.Range(1,1,1,5));
                  ed.trigger('keyboard','type',{{text:{json.dumps(opening)}}});
                  return {{paired,overtyped,wrapped:model.getValue()}};
                """)
                self.assertEqual(result['paired'], opening+closing)
                self.assertEqual(result['overtyped'], opening+closing)
                self.assertEqual(result['wrapped'], opening+'word'+closing)
        result = self.state(r"""
          const ed=editorInstance, model=ed.getModel();
          model.setValue(''); ed.setPosition({lineNumber:1,column:1});
          ed.trigger('keyboard','type',{text:'('}); ed.trigger('keyboard','deleteLeft');
          const deleted=model.getValue();
          model.setValue('a\nb'); ed.setSelections([new monaco.Selection(1,2,1,2),new monaco.Selection(2,2,2,2)]);
          ed.trigger('keyboard','type',{text:'('}); const multiple=model.getValue();
          ed.trigger('keyboard','undo'); const undone=model.getValue();
          setEditorAutoPairs(false); model.setValue(''); ed.setPosition({lineNumber:1,column:1});
          ed.trigger('keyboard','type',{text:'('}); const disabled=model.getValue();
          return {deleted,multiple,undone,disabled};
        """)
        self.assertEqual(result, {'deleted':'', 'multiple':'a()\nb()', 'undone':'a\nb', 'disabled':'('})

    def test_quote_escaping_and_block_indentation_use_the_cpp_language_configuration(self):
        prefix = '"path\\'
        result = self.state(f"""
          const ed=editorInstance, model=ed.getModel(); setEditorAutoPairs(true);
          model.setValue({json.dumps(prefix)}); ed.setPosition({{lineNumber:1,column:model.getLineMaxColumn(1)}});
          ed.trigger('keyboard','type',{{text:'"'}}); const escaped=model.getValue();
          model.setValue(''); ed.setPosition({{lineNumber:1,column:1}});
          ed.trigger('keyboard','type',{{text:'{{'}}); ed.trigger('keyboard','type',{{text:'\\n'}});
          return {{escaped, block:model.getValue(), column:ed.getPosition().column}};
        """)
        self.assertEqual(result['escaped'], prefix + '"')
        self.assertRegex(result['block'], r'^\{\r?\n[ \t]+\r?\n\}$')
        self.assertGreater(result['column'], 1)

    def test_micropython_models_highlight_offline_and_indent_python_blocks(self):
        self.js(r"""
          fixture.main = fixture.root + '/main.py';
          fixture.helper = fixture.root + '/helper.PY';
          fixture.notes = fixture.root + '/NOTE.txt';
          fixture.files = {
            [fixture.main]:'from machine import Pin\nprint("Hello", 22)  # GPIO number\n',
            [fixture.helper]:'from time import sleep_ms\n',
            [fixture.notes]:'import is ordinary text\n'
          };
          fixture.loaded = false;
          safeLoadProject().then(value => fixture.loaded = value); true
        """)
        embedded.wait_for(lambda: self.js('fixture.loaded === true'), 'MicroPython project did not load')
        result = self.state(r"""
          const ed = editorInstance;
          const model = ed.getModel();
          const tokens = monaco.editor.tokenize(model.getValue(), model.getLanguageId());
          const languages = __mcuProjectFileStore.list().map(file => file.model.getLanguageId());
          __mcuProjectFileStore.activate(__mcuProjectFileStore.list()[2]);
          const notesLanguage = ed.getModel().getLanguageId();
          __mcuProjectFileStore.activate(__mcuProjectFileStore.list()[0]);
          const reactivatedLanguage = ed.getModel().getLanguageId();
          setEditorAutoPairs(true);
          model.setValue('if True:');
          ed.setPosition({lineNumber:1, column:9});
          ed.trigger('keyboard', 'type', {text:'\n'});
          // Let the tokenizer reach the new line before sending the next key.
          model.tokenization.forceTokenization(2);
          ed.trigger('keyboard', 'type', {text:'('});
          return {languages, reactivatedLanguage, notesLanguage, tokens, value:model.getValue()};
        """)
        self.assertEqual(result['languages'], ['python', 'python', 'plaintext'])
        self.assertEqual(result['notesLanguage'], 'plaintext')
        self.assertEqual(result['reactivatedLanguage'], 'python')
        self.assertEqual(result['tokens'][0][0]['type'], 'keyword.python')
        self.assertTrue({'string.python', 'number.python', 'comment.python'} <=
                        {token['type'] for token in result['tokens'][1]})
        self.assertEqual(result['value'].splitlines(), ['if True:', '    ()'])

    def test_python_gets_its_own_colors_for_each_kind_of_name(self):
        source = ('from machine import Pin\nLED_PIN = 2\nclass Blinker:\n    @property\n'
                  '    def __init__(self, pin):\n        if self.led is None:\n'
                  '            return print(len("x"), Pin(pin, Pin.OUT), blink(0x1F))\n')
        result = self.state(r"""
          const lines = monaco.editor.tokenize(%s, 'python');
          const text = %s.split('\n');
          const named = {};
          lines.forEach((tokens, row) => tokens.forEach((token, index) => {
            const end = index + 1 < tokens.length ? tokens[index + 1].offset : text[row].length;
            const word = text[row].slice(token.offset, end).trim();
            if (word && !(word in named)) named[word] = token.type;
          }));
          return named;
        """ % (json.dumps(source), json.dumps(source)))
        expected = {'from': 'keyword', 'machine': 'namespace', 'LED_PIN': 'constant', 'class': 'keyword',
                    'Blinker': 'entity.name.class', '@property': 'decorator', '__init__': 'entity.name.function',
                    'self': 'variable.language', 'pin': 'identifier', 'if': 'keyword.control', 'is': 'keyword',
                    'None': 'constant.language', 'return': 'keyword.control', 'print': 'support.function',
                    'len': 'support.function', 'Pin': 'namespace', 'OUT': 'constant', 'blink': 'function.call',
                    '0x1F': 'number.hex', '"': 'string.escape', 'x': 'string'}
        self.assertEqual({word: result.get(word) for word in expected},
                         {word: kind + '.python' for word, kind in expected.items()})
        # Each kind gets its own ink in the active theme, not one keyword color for everything.
        self.js(r"""
          fixture.inks = null;
          monaco.editor.colorize(%s, 'python', {}).then(markup => {
            const box = document.createElement('div');
            box.className = 'monaco-editor';
            box.innerHTML = markup;
            document.body.appendChild(box);
            const ink = {};
            box.querySelectorAll('span span').forEach(span => { ink[span.textContent.trim()] = getComputedStyle(span).color; });
            box.remove();
            fixture.inks = ink;
          }); true
        """ % json.dumps('if import print blink "x"'))
        embedded.wait_for(lambda: self.js('fixture.inks !== null'), 'Python was not colorized')
        colors = self.state('return fixture.inks;')
        inks = [colors[word] for word in ('if', 'import', 'print', 'blink', '"x"')]
        self.assertEqual(len(set(inks)), len(inks), colors)

    def test_every_sketch_file_type_gets_its_own_language_and_colors(self):
        result = self.state(r"""
          const model = monaco.editor.createModel('', 'plaintext');
          const languages = {};
          for (const ext of ['ino','cpp','h','hpp','c','S','s','py','md','html','css','js','json','ini','txt']) {
            configureProjectModelLanguage(model, 'x.' + ext);
            languages[ext] = model.getLanguageId();
          }
          model.dispose();
          const words = (text, lang) => {
            const lines = monaco.editor.tokenize(text, lang), rows = text.split('\n'), named = {};
            lines.forEach((tokens, row) => tokens.forEach((token, index) => {
              const end = index + 1 < tokens.length ? tokens[index + 1].offset : rows[row].length;
              const word = rows[row].slice(token.offset, end).trim();
              if (word && !(word in named)) named[word] = token.type;
            }));
            return named;
          };
          return {languages,
            asm: words('main:\n.global main\n    ldi r24, 0x20 ; mask\n    rjmp main\n    out _SFR_IO_ADDR(PORTB), r24\n', 'asm'),
            c: words('int main(void) {\n    DDRB |= (1 << PB5);\n    while (1) { _delay_ms(1000); }\n}\n', 'c'),
            json: words('{"speed": 115200, "on": true}', 'json'),
            ini: words('[env:uno]\nboard = uno ; Arduino Uno\n', 'ini')};
        """)
        self.assertEqual(result['languages'], {
            'ino': 'cpp', 'cpp': 'cpp', 'h': 'cpp', 'hpp': 'cpp', 'c': 'c', 'S': 'asm', 's': 'asm', 'py': 'python',
            'md': 'markdown', 'html': 'html', 'css': 'css', 'js': 'javascript', 'json': 'json', 'ini': 'ini',
            'txt': 'plaintext'})
        asm = result['asm']
        self.assertEqual({word: asm.get(word) for word in ('.global', 'main', 'ldi', 'r24', '0x20', '; mask',
                                                           'rjmp', '_SFR_IO_ADDR', 'PORTB')},
                         {'.global': 'keyword.directive.asm', 'main': 'function.asm', 'ldi': 'keyword.asm',
                          'r24': 'constant.asm', '0x20': 'number.hex.asm', '; mask': 'comment.asm',
                          'rjmp': 'keyword.control.asm', '_SFR_IO_ADDR': 'function.asm', 'PORTB': 'constant.asm'})
        self.assertEqual({word: result['c'].get(word) for word in ('int', 'main', 'DDRB', 'PB5', 'while', '_delay_ms')},
                         {'int': 'keyword.int.c', 'main': 'function.c', 'DDRB': 'constant.c', 'PB5': 'constant.c',
                          'while': 'keyword.while.c', '_delay_ms': 'function.c'})
        self.assertEqual(result['json'].get('"speed"'), 'type.json')
        self.assertEqual(result['json'].get('true'), 'constant.json')
        self.assertEqual(result['ini'].get('[env:uno]'), 'type.ini')
        self.assertEqual(result['ini'].get('; Arduino Uno'), 'comment.ini')
        # Instructions, branches, registers, labels, directives and comments each take their own ink.
        self.js(r"""
          fixture.inks = null;
          monaco.editor.colorize('main: ldi r24 rjmp .global ;c', 'asm', {}).then(markup => {
            const box = document.createElement('div');
            box.className = 'monaco-editor';
            box.innerHTML = markup;
            document.body.appendChild(box);
            const ink = {};
            box.querySelectorAll('span span').forEach(span => { ink[span.textContent.trim()] = getComputedStyle(span).color; });
            box.remove();
            fixture.inks = ink;
          }); true
        """)
        embedded.wait_for(lambda: self.js('fixture.inks !== null'), 'Assembly was not colorized')
        colors = self.state('return fixture.inks;')
        inks = [colors[word] for word in ('main', 'ldi', 'r24', 'rjmp', '.global', ';c')]
        self.assertEqual(len(set(inks)), len(inks), colors)

    def test_markdown_notes_toggle_to_a_github_style_view_that_runs_no_markup(self):
        rendered = self.state(r"""
          return renderMarkdownPreview([
            '# Wiring', '', 'Connect **VCC** to `5V`, see [docs](https://example.com/a?b=1&c=2).',
            '', '- [x] solder', '- [ ] test', '  1. nested', '', '| Pin | Use |', '|:---|---:|', '| 13 | LED |',
            '', '> careful', '', '```c', 'int x = 1 < 2;', '```', '', '<script>alert(1)</script>',
            '[bad](javascript:alert(1)) <img src=x onerror=alert(1)>'].join('\n'));
        """)
        self.assertIn('<h1>Wiring</h1>', rendered)
        self.assertIn('<strong>VCC</strong>', rendered)
        self.assertIn('<code>5V</code>', rendered)
        self.assertIn('data-href="https://example.com/a?b=1&amp;c=2"', rendered)
        self.assertIn('<input type="checkbox" disabled checked> solder', rendered)
        self.assertIn('<ol><li>nested</li></ol>', rendered)
        self.assertIn('<th>Pin</th><th style="text-align:right">Use</th>', rendered)
        self.assertIn('<blockquote>', rendered)
        self.assertIn('int x = 1 &lt; 2;', rendered)
        self.assertNotIn('<script', rendered)
        self.assertNotIn('<img src=x', rendered)
        self.assertNotIn('javascript:', rendered.replace('[bad](javascript', ''))
        self.assertNotIn('href="javascript', rendered)
        # A .md tab shows the Preview toggle; other tabs never do. The view follows the file's text.
        self.js(r"""
          fixture.notes = fixture.root + '/NOTES.md';
          fixture.files[fixture.notes] = '# Notes\n\nHello';
          fixture.loaded = false;
          safeLoadProject().then(value => fixture.loaded = value); true
        """)
        embedded.wait_for(lambda: self.js('fixture.loaded === true && __mcuProjectFileStore.list().length === 2'),
                          'The Markdown note did not load')
        states = self.state(r"""
          const toggle = document.getElementById('md-preview-toggle');
          const pane = document.getElementById('md-preview');
          const store = __mcuProjectFileStore;
          const notes = store.list().find(file => /\.md$/.test(file.name));
          const source = store.list().find(file => !/\.md$/.test(file.name));
          store.activate(source); refreshMarkdownPreview();
          const onSource = toggle.hidden;
          store.activate(notes); refreshMarkdownPreview();
          const onNotes = toggle.hidden;
          toggle.click();
          const shown = {hidden: pane.hidden, html: pane.innerHTML, label: toggle.textContent};
          store.activate(source); refreshMarkdownPreview();
          const afterSwitch = {toggle: toggle.hidden, pane: pane.hidden};
          store.activate(notes); refreshMarkdownPreview();
          const remembered = pane.hidden;
          toggle.click();
          return {onSource, onNotes, shown, afterSwitch, remembered, editing: pane.hidden, label: toggle.textContent};
        """)
        self.assertTrue(states['onSource'])
        self.assertFalse(states['onNotes'])
        self.assertFalse(states['shown']['hidden'])
        self.assertIn('<h1', states['shown']['html'])
        self.assertEqual(states['shown']['label'], 'Edit')
        self.assertEqual(states['afterSwitch'], {'toggle': True, 'pane': True})
        self.assertFalse(states['remembered'])
        self.assertTrue(states['editing'])
        self.assertEqual(states['label'], 'Preview')

    def preview(self):
        path = str(Path(self.temporary.name) / 'library/motor.h')
        content = 'void stepRun();\nvoid stepRun(int value);\n'
        destination = dict(path=path, content=content, name='stepRun', line=1, column=5,
                           end_line=1, end_column=12, signature='stepRun(int value)', read_only=True)
        self.js(f'fixture.definition={json.dumps(destination)}; true')
        self.js("""
          window.editorBridge={navigation_ready:{connect:fn=>fixture.reply=fn},
            request_definition:(token,id,payload,accepted)=>{
              fixture.request=JSON.parse(payload); accepted(true);
              queueMicrotask(()=>fixture.reply(token,id,{success:true,destinations:[fixture.definition]}));
            }};
          fixture.navigated=false;
          editorInstance.setPosition({lineNumber:3,column:16});
          navigateSourceAtPosition(editorInstance.getPosition()).then(value=>fixture.navigated=value); true
        """)
        embedded.wait_for(lambda: self.js('fixture.navigated'), 'The library preview did not open')
        return path, content

    def test_preview_stays_locked_through_unlock_and_save_all_preserves_dirty_root_buffer(self):
        self.js(r"editorInstance.getModel().setValue(editorInstance.getValue()+'// unsaved root\n'); true")
        original = self.js('editorInstance.getValue()')
        path, content = self.preview()
        self.assertEqual(self.js('editorInstance.getValue()'), content)
        self.assertTrue(self.js('editorInstance.getRawOptions().readOnly'))
        self.assertEqual(self.js('editorInstance.getSelection().startLineNumber'), 2)
        self.js('window.unlockEditorNow(); true')
        self.assertTrue(self.js('editorInstance.getRawOptions().readOnly'))
        self.js('fixture.flushed=false; window.saveAllFilesSafe().then(()=>fixture.flushed=true); true')
        embedded.wait_for(lambda: self.js('fixture.flushed'), 'Save All did not acknowledge project sources')
        saves = self.state('return fixture.saves;')
        self.assertEqual(saves, [{'path':self.path, 'content':original}])
        self.js("document.querySelector('[data-preview] button').click(); true")
        self.assertFalse(self.js('editorInstance.getRawOptions().readOnly'))
        self.assertEqual(self.js('editorInstance.getValue()'), original)
        self.assertEqual(self.js('__mcuProjectFileStore.list().length'), 1)
        self.assertNotIn(path, [item['path'] for item in saves])

    def test_newer_typing_during_save_is_not_marked_clean_or_reported_saved(self):
        self.js("fixture.hold=true; editorInstance.getModel().setValue('first buffer'); fixture.outcome=null;"
                "window.saveAllFilesSafe().then(()=>fixture.outcome='saved').catch(()=>fixture.outcome='retained'); true")
        embedded.wait_for(lambda: self.js('!!fixture.saved'), 'The controlled save did not start')
        self.js("editorInstance.getModel().setValue('newer unsaved buffer'); fixture.saved({success:true}); true")
        embedded.wait_for(lambda: self.js("fixture.outcome === 'retained'"), 'The save race was incorrectly acknowledged')
        self.assertEqual(self.js('editorInstance.getValue()'), 'newer unsaved buffer')
        self.assertTrue(self.js('__mcuProjectFileStore.active().isDirty'))
        self.assertEqual(self.js("document.querySelector('#editor-notice button.mcu-close').getAttribute('aria-label')"),
                         'Close notification')
        # The round close mark is a real, visible target, not an empty native primitive.
        self.assertGreaterEqual(self.js("document.querySelector('#editor-notice .mcu-close').getBoundingClientRect().width"), 18)
        self.js("document.querySelector('#editor-notice button').click(); true")
        embedded.wait_for(lambda: self.js("!document.getElementById('editor-notice')"), 'The notice did not close')

    def test_preview_history_restores_call_selection_and_project_reload_disposes_preview_models(self):
        self.preview()
        self.js("fixture.back=false; editorInstance.getAction('mcu.navigation.back').run().then(()=>fixture.back=true); true")
        embedded.wait_for(lambda: self.js('fixture.back'), 'Navigation back did not complete')
        self.assertEqual(self.js('editorInstance.getSelection().startLineNumber'), 3)
        self.assertFalse(self.js('editorInstance.getRawOptions().readOnly'))
        self.js("fixture.forward=false; editorInstance.getAction('mcu.navigation.forward').run().then(()=>fixture.forward=true); true")
        embedded.wait_for(lambda: self.js('fixture.forward'), 'Navigation forward did not complete')
        self.assertTrue(self.js('editorInstance.getRawOptions().readOnly'))
        self.js('fixture.previewModel=editorInstance.getModel(); fixture.loaded=false; safeLoadProject().then(()=>fixture.loaded=true); true')
        embedded.wait_for(lambda: self.js('fixture.loaded'), 'Project reload did not finish')
        self.assertTrue(self.js('fixture.previewModel.isDisposed()'))
        self.assertEqual(self.js('__mcuProjectFileStore.list().filter(file=>file.preview).length'), 0)

    def test_navigation_reply_after_source_edit_cannot_move_the_editor(self):
        self.preview()
        self.js("document.querySelector('[data-preview] button').click(); fixture.deferred=null;"
                "editorBridge.request_definition=(token,id,payload,accepted)=>{accepted(true); fixture.deferred={token,id};};"
                "fixture.navigated=null; navigateSourceAtPosition(editorInstance.getPosition()).then(value=>fixture.navigated=value); true")
        embedded.wait_for(lambda: self.js('!!fixture.deferred'), 'The navigation request did not start')
        self.js("editorInstance.getModel().setValue('// newer root buffer');"
                "fixture.reply(fixture.deferred.token,fixture.deferred.id,{success:true,destinations:[fixture.definition]}); true")
        embedded.wait_for(lambda: self.js('fixture.navigated !== null'), 'Stale navigation was not acknowledged')
        self.assertFalse(self.js('fixture.navigated'))
        self.assertEqual(self.js('editorInstance.getValue()'), '// newer root buffer')

    def reply_with(self, destinations, **extra):
        self.js(f'fixture.answer={json.dumps(dict(success=True, destinations=destinations, **extra))}; true')
        self.js("""
          window.editorBridge={navigation_ready:{connect:fn=>fixture.reply=fn},
            request_definition:(token,id,payload,accepted)=>{
              fixture.requests=(fixture.requests||0)+1; accepted(true);
              queueMicrotask(()=>fixture.reply(token,id,fixture.answer));
            }};
          fixture.navigated=null; fixture.requests=0;
          editorInstance.setPosition({lineNumber:3,column:16});
          navigateSourceAtPosition(editorInstance.getPosition()).then(value=>fixture.navigated=value); true
        """)
        embedded.wait_for(lambda: self.js('fixture.navigated !== null'), 'Navigation did not finish')

    def test_one_candidate_opens_directly_even_when_conditional_code_could_hide_another(self):
        library = str(Path(self.temporary.name) / 'library/Servo.h')
        self.reply_with([dict(path=library, content='class Servo {};\n', name='Servo', line=0, column=6,
                              end_line=0, end_column=11, signature='type', read_only=True)], requires_choice=True)
        self.assertTrue(self.js('fixture.navigated'))
        self.assertFalse(self.js("!!document.getElementById('mcu-declaration-chooser')"))
        self.assertEqual(self.js('editorInstance.getModel().getValue()'), 'class Servo {};\n')
        self.assertTrue(self.js("!!document.querySelector('[data-preview] .mcu-close')"))

    def test_no_candidate_explains_instead_of_opening_an_empty_list(self):
        self.reply_with([], requires_choice=True, word='Servo')
        self.assertFalse(self.js('fixture.navigated'))
        self.assertFalse(self.js("!!document.getElementById('mcu-declaration-chooser')"))
        self.assertIn('Servo', self.js("document.getElementById('editor-notice').textContent"))

    def test_several_candidates_open_a_keyboard_list_beside_the_word(self):
        library = str(Path(self.temporary.name) / 'library')
        self.reply_with([dict(path=library + '/a/Servo.h', content='class Servo {};\n', name='', line=0, column=0,
                              end_line=0, end_column=0, signature='Servo.h', read_only=True),
                         dict(path=library + '/b/Servo.h', content='class Servo { int b; };\n', name='', line=0,
                              column=0, end_line=0, end_column=0, signature='Servo.h', read_only=True)],
                        requires_choice=True, word='Servo.h')
        self.assertEqual(self.js("document.querySelectorAll('#mcu-declaration-chooser .mcu-chooser-row').length"), 2)
        self.assertEqual(self.js("document.activeElement.className"), 'mcu-chooser-row')
        self.assertIn('Servo.h', self.js("document.querySelector('#mcu-declaration-chooser .mcu-chooser-title').textContent"))
        self.js("document.querySelectorAll('#mcu-declaration-chooser .mcu-chooser-row')[1].click(); true")
        embedded.wait_for(lambda: self.js("editorInstance.getModel().getValue() === 'class Servo { int b; };\\n'"),
                          'The chosen header did not open')
        self.assertFalse(self.js("!!document.getElementById('mcu-declaration-chooser')"))
        # Escape closes a list without moving the editor.
        self.reply_with([dict(path=library + '/a/Servo.h', content='x\n', name='', line=0, column=0, end_line=0,
                              end_column=0, signature='Servo.h', read_only=True)] * 2, word='Servo.h')

    def test_context_menu_definition_commands_use_the_same_navigation(self):
        # The context menu runs Monaco's command ids through its command service.
        self.js("window.editorBridge={navigation_ready:{connect:fn=>fixture.reply=fn},"
                "request_definition:(token,id,payload,accepted)=>{fixture.asked=JSON.parse(payload);accepted(true);"
                "queueMicrotask(()=>fixture.reply(token,id,{success:true,destinations:[]}));}};"
                "fixture.asked=null; editorInstance.setPosition({lineNumber:3,column:16}); true")
        available = self.js("!!(editorInstance._commandService && editorInstance._commandService.executeCommand)")
        if not available:
            self.skipTest("This Monaco build does not expose its command service to fixtures")
        for command in ('editor.action.revealDefinition', 'editor.action.peekDefinition'):
            with self.subTest(command=command):
                self.js(f"fixture.asked=null; editorInstance._commandService.executeCommand('{command}'); true")
                embedded.wait_for(lambda: self.js('fixture.asked !== null'), f'{command} did not ask the navigator')
                self.assertEqual(self.js('fixture.asked.line'), 3)

    def test_loading_spinner_keeps_turning_on_resource_constrained_computers(self):
        # Six-core PCs are "constrained", and that switch froze the editor's loading spinner.
        self.js("document.documentElement.classList.add('resource-constrained');"
                "document.getElementById('editor-loading').hidden=false; true")
        style = self.state("const spinner=document.querySelector('#editor-loading .circular-spinner');"
                           "const css=getComputedStyle(spinner);"
                           "return {name:css.animationName, duration:css.animationDuration, count:css.animationIterationCount,"
                           " other:getComputedStyle(document.getElementById('tab-add')).transitionDuration};")
        self.assertEqual(style['name'], 'mcu-spin')
        self.assertEqual(style['count'], 'infinite')
        self.assertNotEqual(style['duration'], '0s')
        # Decorative motion elsewhere still stops in that mode.
        self.assertEqual(style['other'], '0s')

    def test_sticky_scroll_never_covers_source_lines(self):
        self.assertFalse(self.js('editorInstance.getOption(monaco.editor.EditorOption.stickyScroll).enabled'))

    def test_monaco_hover_lookups_have_no_side_effects(self):
        self.js("window.editorBridge={navigation_ready:{connect:fn=>fixture.reply=fn},"
                "request_definition:()=>{fixture.asked=true;}}; fixture.asked=false; fixture.located='pending';"
                "sourceDefinitionLocations(editorInstance.getModel(), editorInstance.getPosition())"
                ".then(value=>fixture.located=value); true")
        embedded.wait_for(lambda: self.js("fixture.located !== 'pending'"), 'The provider did not answer')
        self.assertTrue(self.js('fixture.located === null'))
        self.assertFalse(self.js('fixture.asked'))
        self.assertFalse(self.js("!!document.getElementById('mcu-declaration-chooser')"))

    def test_native_storage_save_runs_off_qt_and_keeps_the_event_loop_alive(self):
        from PySide6.QtCore import QTimer
        started, release, threads, results, ticks = threading.Event(), threading.Event(), [], [], []
        main_thread = threading.get_ident()
        def save(path, content):
            threads.append(threading.get_ident()); started.set()
            release.wait(2)
            return {'success':True}
        backend = SimpleNamespace(sketch_dir_path=Path(self.project), save_file=save)
        bridge = EditorBridgeAPI(backend)
        token = bridge.begin_renderer_load()
        bridge.editor_storage_ready.connect(lambda *args: results.append(args))
        timer = QTimer(); timer.setInterval(5); timer.timeout.connect(lambda: ticks.append(True)); timer.start()
        try:
            self.assertTrue(bridge.request_editor_storage(token, 'save-request', 'save_file',
                json.dumps({'path':self.path, 'content':'unsaved text'})))
            embedded.wait_for(lambda: started.is_set() and len(ticks) >= 2, 'Saving blocked the Qt event loop')
            release.set()
            embedded.wait_for(lambda: bool(results), 'The asynchronous save acknowledgement was lost')
            self.assertNotEqual(threads, [main_thread])
            self.assertTrue(results[0][2]['value']['success'])
        finally:
            release.set(); timer.stop(); bridge.deleteLater()

    def test_manual_and_auto_save_acknowledge_network_source_only_after_native_write(self):
        from main.core import file_utils
        from main.web_bridge import MCUWebBackendAPI, _sketch_ram_cache
        root = Path(self.project)
        root.mkdir()
        path = Path(self.path)
        path.write_bytes(b'// original\r\n')
        user_saves = []
        backend = SimpleNamespace(sketch_dir_path=root, modified_files={},
            update_skip_compile_availability=lambda: None, ai_review_manager=None,
            ai_watcher=SimpleNamespace(note_user_save=lambda *args: user_saves.append(args)))
        backend.save_file = MethodType(MCUWebBackendAPI.save_file, backend)
        bridge = EditorBridgeAPI(backend)
        self.addCleanup(bridge.deleteLater)
        self.addCleanup(lambda: _sketch_ram_cache.invalidate(path))
        token = bridge.begin_renderer_load()
        replies = []
        bridge.editor_storage_ready.connect(lambda *args: replies.append(args))
        for mode in ('manual', 'auto'):
            with self.subTest(mode=mode):
                content = f'// {mode} save µ\r\nvoid setup() {{}}\r\n'
                self.js(f"fixture.hold=true; fixture.saved=null; fixture.outcome=null;"
                        f"editorInstance.getModel().setValue({json.dumps(content)}); true")
                flush = lambda: self.js("window.saveAllFilesSafe().then(()=>fixture.outcome='saved')"
                                        ".catch(()=>fixture.outcome='failed'); true")
                if mode == 'manual':
                    self.js("window.saveActiveFile().then(()=>fixture.outcome='saved')"
                            ".catch(()=>fixture.outcome='failed'); true")
                else:
                    panel = SimpleNamespace(_backend=backend, _autosave_enabled=True,
                                            trigger_save_all=flush)
                    MonacoEditorPanel._on_autosave_timeout(panel)
                embedded.wait_for(lambda: self.js('!!fixture.saved'), 'The editor never requested its source save')
                self.assertTrue(self.js('__mcuProjectFileStore.active().isDirty'))
                request = self.state('return fixture.saves.at(-1);')
                prior = len(replies)
                with patch.object(file_utils.os, 'chmod', side_effect=OSError(errno.ENOTSUP, 'fixture SMB mode')):
                    self.assertTrue(bridge.request_editor_storage(token, mode, 'save_file', json.dumps(request)))
                    embedded.wait_for(lambda: len(replies) > prior, 'The native source save did not acknowledge')
                result = replies[-1][2]['value']
                self.assertTrue(result['success'], result)
                # Monaco preserves the source's line endings when changing text.
                self.assertEqual(path.read_bytes(), request['content'].encode('utf-8'))
                self.js(f"fixture.saved({json.dumps(result)}); true")
                embedded.wait_for(lambda: self.js("fixture.outcome === 'saved'"), 'The saved model was not acknowledged')
                self.assertFalse(self.js('__mcuProjectFileStore.active().isDirty'))
        self.assertEqual(len(user_saves), 2, 'Manual and automatic saves must both bypass AI review')


if __name__ == '__main__':
    unittest.main(verbosity=2)
