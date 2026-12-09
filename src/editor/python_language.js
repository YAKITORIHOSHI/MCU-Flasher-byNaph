/*
 * Adapted from Monaco Editor v0.52.2's Python grammar and editor configuration.
 * https://github.com/microsoft/monaco-editor/blob/v0.52.2/src/basic-languages/python/python.ts
 *
 * The MIT License (MIT)
 *
 * Copyright (c) 2016 - present Microsoft Corporation
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
(() => {
  'use strict';

  const configuration = {
    comments: {
      lineComment: '#',
      blockComment: ["'''", "'''"]
    },
    brackets: [
      ['{', '}'],
      ['[', ']'],
      ['(', ')']
    ],
    autoClosingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: '"', close: '"', notIn: ['string'] },
      { open: "'", close: "'", notIn: ['string', 'comment'] }
    ],
    surroundingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: '"', close: '"' },
      { open: "'", close: "'" }
    ],
    onEnterRules: [
      {
        beforeText: new RegExp(
          '^\\s*(?:def|class|for|if|elif|else|while|try|with|finally|except|async|match|case).*?:\\s*$'
        ),
        action: { indentAction: monaco.languages.IndentAction.Indent }
      }
    ],
    folding: {
      offSide: true,
      markers: {
        start: new RegExp('^\\s*#region\\b'),
        end: new RegExp('^\\s*#endregion\\b')
      }
    }
  };

  const tokenizer = {
    defaultToken: '',
    tokenPostfix: '.python',

    // Statement keywords; control flow, constants, self/cls and builtins each get their own color.
    keywords: [
      'and', 'as', 'assert', 'class', 'def', 'del', 'from', 'global', 'import', 'in', 'is', 'lambda',
      'nonlocal', 'not', 'or'
    ],
    controlKeywords: [
      'async', 'await', 'break', 'case', 'continue', 'elif', 'else', 'except', 'finally', 'for', 'if',
      'match', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield'
    ],
    constants: [
      'False', 'None', 'True', 'NotImplemented', 'Ellipsis', '__debug__'
    ],
    language: [
      'self', 'cls'
    ],
    builtins: [
      'print', 'exec', 'type', 'int', 'float', 'complex', 'hex', 'abs', 'all', 'any', 'bin', 'bool', 'bytearray', 'callable',
      'chr', 'classmethod', 'compile', 'delattr', 'dict', 'dir', 'divmod', 'enumerate', 'eval', 'filter',
      'format', 'frozenset', 'getattr', 'globals', 'hasattr', 'hash', 'help', 'id', 'input', 'isinstance',
      'issubclass', 'iter', 'len', 'locals', 'list', 'map', 'max', 'memoryview', 'min', 'next', 'object',
      'oct', 'open', 'ord', 'pow', 'property', 'reversed', 'range', 'repr', 'round', 'set', 'setattr',
      'slice', 'sorted', 'staticmethod', 'str', 'sum', 'super', 'tuple', 'vars', 'zip', '__import__', 'ascii',
      'breakpoint', 'bytes', 'BaseException', 'Exception', 'ArithmeticError', 'AssertionError',
      'AttributeError', 'EOFError', 'ImportError', 'IndexError', 'KeyError', 'KeyboardInterrupt',
      'MemoryError', 'NameError', 'NotImplementedError', 'OSError', 'OverflowError', 'RuntimeError',
      'StopIteration', 'SyntaxError', 'SystemExit', 'TypeError', 'TimeoutError', 'ValueError',
      'ZeroDivisionError'
    ],

    brackets: [
      { open: '{', close: '}', token: 'delimiter.curly' },
      { open: '[', close: ']', token: 'delimiter.bracket' },
      { open: '(', close: ')', token: 'delimiter.parenthesis' }
    ],

    tokenizer: {
      root: [
        { include: '@whitespace' },
        { include: '@numbers' },
        { include: '@strings' },

        [/[,:;]/, 'delimiter'],
        [/[{}\[\]()]/, '@brackets'],
        [/->|:=|\*\*=?|\/\/=?|[-+*\/%&|^~<>!=]=?/, 'operator'],

        // Names a definition introduces, modules, decorators and dunders, then any name by
        // what it is: a call, a class (Capitalized), a constant (ALL_CAPS) or a variable.
        [/(def)(\s+)([a-zA-Z_]\w*)/, ['keyword', 'white', 'entity.name.function']],
        [/(class)(\s+)([a-zA-Z_]\w*)/, ['keyword', 'white', 'entity.name.class']],
        [/(import|from)(\s+)([a-zA-Z_][\w.]*)/, ['keyword', 'white', 'namespace']],
        [/@[a-zA-Z_][\w.]*/, 'decorator'],
        [/__[a-zA-Z]\w*__/, 'magic'],
        [/[a-zA-Z_]\w*(?=\s*\()/, { cases: {
          '@keywords': 'keyword', '@controlKeywords': 'keyword.control', '@builtins': 'support.function',
          '@language': 'variable.language', '@constants': 'constant.language', '[A-Z]\\w*': 'type',
          '@default': 'function.call'
        } }],
        [/[a-zA-Z_]\w*/, { cases: {
          '@keywords': 'keyword', '@controlKeywords': 'keyword.control', '@builtins': 'support.function',
          '@language': 'variable.language', '@constants': 'constant.language',
          '[A-Z][A-Z0-9_]+': 'constant', '[A-Z]\\w*': 'type', '@default': 'identifier'
        } }]
      ],

      // Deal with white space, including single and multi-line comments
      whitespace: [
        [/\s+/, 'white'],
        [/#.*$/, 'comment'],
        [/'''/, 'string', '@endDocString'],
        [/"""/, 'string', '@endDblDocString']
      ],
      endDocString: [
        [/[^']+/, 'string'],
        [/\\'/, 'string'],
        [/'''/, 'string', '@popall'],
        [/'/, 'string']
      ],
      endDblDocString: [
        [/[^"]+/, 'string'],
        [/\\"/, 'string'],
        [/"""/, 'string', '@popall'],
        [/"/, 'string']
      ],

      // Recognize hex, negatives, decimals, imaginaries, longs, and scientific notation
      numbers: [
        [/-?0x([abcdef]|[ABCDEF]|\d)+[lL]?/, 'number.hex'],
        [/-?(\d*\.)?\d+([eE][+\-]?\d+)?[jJ]?[lL]?/, 'number']
      ],

      // Recognize strings, including those broken across lines with \ (but not without)
      strings: [
        [/'$/, 'string.escape', '@popall'],
        [/f'{1,3}/, 'string.escape', '@fStringBody'],
        [/'/, 'string.escape', '@stringBody'],
        [/"$/, 'string.escape', '@popall'],
        [/f"{1,3}/, 'string.escape', '@fDblStringBody'],
        [/"/, 'string.escape', '@dblStringBody']
      ],
      fStringBody: [
        [/[^\\'\{\}]+$/, 'string', '@popall'],
        [/[^\\'\{\}]+/, 'string'],
        [/\{[^\}':!=]+/, 'identifier', '@fStringDetail'],
        [/\\./, 'string'],
        [/'/, 'string.escape', '@popall'],
        [/\\$/, 'string']
      ],
      stringBody: [
        [/[^\\']+$/, 'string', '@popall'],
        [/[^\\']+/, 'string'],
        [/\\./, 'string'],
        [/'/, 'string.escape', '@popall'],
        [/\\$/, 'string']
      ],
      fDblStringBody: [
        [/[^\\"\{\}]+$/, 'string', '@popall'],
        [/[^\\"\{\}]+/, 'string'],
        [/\{[^\}':!=]+/, 'identifier', '@fStringDetail'],
        [/\\./, 'string'],
        [/"/, 'string.escape', '@popall'],
        [/\\$/, 'string']
      ],
      dblStringBody: [
        [/[^\\"]+$/, 'string', '@popall'],
        [/[^\\"]+/, 'string'],
        [/\\./, 'string'],
        [/"/, 'string.escape', '@popall'],
        [/\\$/, 'string']
      ],
      fStringDetail: [
        [/[:][^}]+/, 'string'],
        [/[!][ars]/, 'string'], // only !a, !r, !s are supported by f-strings: https://docs.python.org/3/tutorial/inputoutput.html#formatted-string-literals
        [/=/, 'string'],
        [/\}/, 'identifier', '@pop']
      ]
    }
  };

  monaco.languages.register({id: 'python', aliases: ['Python', 'python'], extensions: ['.py']});
  monaco.languages.setLanguageConfiguration('python', configuration);
  monaco.languages.setMonarchTokensProvider('python', tokenizer);
})();
