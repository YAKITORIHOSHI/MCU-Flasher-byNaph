/*
 * Adapted from Monaco Editor v0.52.2's HTML, CSS, JavaScript and TypeScript grammars and editor
 * configurations, which the offline editor bundle leaves out.
 * https://github.com/microsoft/monaco-editor/tree/v0.52.2/src/basic-languages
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

  // ---- typescript.ts
  const typescriptConf = {
    wordPattern:
      /(-?\d*\.\d\w*)|([^\`\~\!\@\#\%\^\&\*\(\)\-\=\+\[\{\]\}\\\|\;\:\'\"\,\.\<\>\/\?\s]+)/g,

    comments: {
      lineComment: '//',
      blockComment: ['/*', '*/']
    },

    brackets: [
      ['{', '}'],
      ['[', ']'],
      ['(', ')']
    ],

    onEnterRules: [
      {
        // e.g. /** | */
        beforeText: /^\s*\/\*\*(?!\/)([^\*]|\*(?!\/))*$/,
        afterText: /^\s*\*\/$/,
        action: {
          indentAction: monaco.languages.IndentAction.IndentOutdent,
          appendText: ' * '
        }
      },
      {
        // e.g. /** ...|
        beforeText: /^\s*\/\*\*(?!\/)([^\*]|\*(?!\/))*$/,
        action: {
          indentAction: monaco.languages.IndentAction.None,
          appendText: ' * '
        }
      },
      {
        // e.g.  * ...|
        beforeText: /^(\t|(\ \ ))*\ \*(\ ([^\*]|\*(?!\/))*)?$/,
        action: {
          indentAction: monaco.languages.IndentAction.None,
          appendText: '* '
        }
      },
      {
        // e.g.  */|
        beforeText: /^(\t|(\ \ ))*\ \*\/\s*$/,
        action: {
          indentAction: monaco.languages.IndentAction.None,
          removeText: 1
        }
      }
    ],

    autoClosingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: '"', close: '"', notIn: ['string'] },
      { open: "'", close: "'", notIn: ['string', 'comment'] },
      { open: '`', close: '`', notIn: ['string', 'comment'] },
      { open: '/**', close: ' */', notIn: ['string'] }
    ],

    folding: {
      markers: {
        start: new RegExp('^\\s*//\\s*#?region\\b'),
        end: new RegExp('^\\s*//\\s*#?endregion\\b')
      }
    }
  };

  const typescriptLanguage = {
    // Set defaultToken to invalid to see what you do not tokenize yet
    defaultToken: 'invalid',
    tokenPostfix: '.ts',

    keywords: [
      // Should match the keys of textToKeywordObj in
      // https://github.com/microsoft/TypeScript/blob/master/src/compiler/scanner.ts
      'abstract',
      'any',
      'as',
      'asserts',
      'bigint',
      'boolean',
      'break',
      'case',
      'catch',
      'class',
      'continue',
      'const',
      'constructor',
      'debugger',
      'declare',
      'default',
      'delete',
      'do',
      'else',
      'enum',
      'export',
      'extends',
      'false',
      'finally',
      'for',
      'from',
      'function',
      'get',
      'if',
      'implements',
      'import',
      'in',
      'infer',
      'instanceof',
      'interface',
      'is',
      'keyof',
      'let',
      'module',
      'namespace',
      'never',
      'new',
      'null',
      'number',
      'object',
      'out',
      'package',
      'private',
      'protected',
      'public',
      'override',
      'readonly',
      'require',
      'global',
      'return',
      'satisfies',
      'set',
      'static',
      'string',
      'super',
      'switch',
      'symbol',
      'this',
      'throw',
      'true',
      'try',
      'type',
      'typeof',
      'undefined',
      'unique',
      'unknown',
      'var',
      'void',
      'while',
      'with',
      'yield',
      'async',
      'await',
      'of'
    ],

    operators: [
      '<=',
      '>=',
      '==',
      '!=',
      '===',
      '!==',
      '=>',
      '+',
      '-',
      '**',
      '*',
      '/',
      '%',
      '++',
      '--',
      '<<',
      '</',
      '>>',
      '>>>',
      '&',
      '|',
      '^',
      '!',
      '~',
      '&&',
      '||',
      '??',
      '?',
      ':',
      '=',
      '+=',
      '-=',
      '*=',
      '**=',
      '/=',
      '%=',
      '<<=',
      '>>=',
      '>>>=',
      '&=',
      '|=',
      '^=',
      '@'
    ],

    // we include these common regular expressions
    symbols: /[=><!~?:&|+\-*\/\^%]+/,
    escapes: /\\(?:[abfnrtv\\"']|x[0-9A-Fa-f]{1,4}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8})/,
    digits: /\d+(_+\d+)*/,
    octaldigits: /[0-7]+(_+[0-7]+)*/,
    binarydigits: /[0-1]+(_+[0-1]+)*/,
    hexdigits: /[[0-9a-fA-F]+(_+[0-9a-fA-F]+)*/,

    regexpctl: /[(){}\[\]\$\^|\-*+?\.]/,
    regexpesc: /\\(?:[bBdDfnrstvwWn0\\\/]|@regexpctl|c[A-Z]|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4})/,

    // The main tokenizer for our languages
    tokenizer: {
      root: [[/[{}]/, 'delimiter.bracket'], { include: 'common' }],

      common: [
        // identifiers and keywords
        [
          /#?[a-z_$][\w$]*/,
          {
            cases: {
              '@keywords': 'keyword',
              '@default': 'identifier'
            }
          }
        ],
        [/[A-Z][\w\$]*/, 'type.identifier'], // to show class names nicely
        // [/[A-Z][\w\$]*/, 'identifier'],

        // whitespace
        { include: '@whitespace' },

        // regular expression: ensure it is terminated before beginning (otherwise it is an opeator)
        [
          /\/(?=([^\\\/]|\\.)+\/([dgimsuy]*)(\s*)(\.|;|,|\)|\]|\}|$))/,
          { token: 'regexp', bracket: '@open', next: '@regexp' }
        ],

        // delimiters and operators
        [/[()\[\]]/, '@brackets'],
        [/[<>](?!@symbols)/, '@brackets'],
        [/!(?=([^=]|$))/, 'delimiter'],
        [
          /@symbols/,
          {
            cases: {
              '@operators': 'delimiter',
              '@default': ''
            }
          }
        ],

        // numbers
        [/(@digits)[eE]([\-+]?(@digits))?/, 'number.float'],
        [/(@digits)\.(@digits)([eE][\-+]?(@digits))?/, 'number.float'],
        [/0[xX](@hexdigits)n?/, 'number.hex'],
        [/0[oO]?(@octaldigits)n?/, 'number.octal'],
        [/0[bB](@binarydigits)n?/, 'number.binary'],
        [/(@digits)n?/, 'number'],

        // delimiter: after number because of .\d floats
        [/[;,.]/, 'delimiter'],

        // strings
        [/"([^"\\]|\\.)*$/, 'string.invalid'], // non-teminated string
        [/'([^'\\]|\\.)*$/, 'string.invalid'], // non-teminated string
        [/"/, 'string', '@string_double'],
        [/'/, 'string', '@string_single'],
        [/`/, 'string', '@string_backtick']
      ],

      whitespace: [
        [/[ \t\r\n]+/, ''],
        [/\/\*\*(?!\/)/, 'comment.doc', '@jsdoc'],
        [/\/\*/, 'comment', '@comment'],
        [/\/\/.*$/, 'comment']
      ],

      comment: [
        [/[^\/*]+/, 'comment'],
        [/\*\//, 'comment', '@pop'],
        [/[\/*]/, 'comment']
      ],

      jsdoc: [
        [/[^\/*]+/, 'comment.doc'],
        [/\*\//, 'comment.doc', '@pop'],
        [/[\/*]/, 'comment.doc']
      ],

      // We match regular expression quite precisely
      regexp: [
        [
          /(\{)(\d+(?:,\d*)?)(\})/,
          ['regexp.escape.control', 'regexp.escape.control', 'regexp.escape.control']
        ],
        [
          /(\[)(\^?)(?=(?:[^\]\\\/]|\\.)+)/,
          ['regexp.escape.control', { token: 'regexp.escape.control', next: '@regexrange' }]
        ],
        [/(\()(\?:|\?=|\?!)/, ['regexp.escape.control', 'regexp.escape.control']],
        [/[()]/, 'regexp.escape.control'],
        [/@regexpctl/, 'regexp.escape.control'],
        [/[^\\\/]/, 'regexp'],
        [/@regexpesc/, 'regexp.escape'],
        [/\\\./, 'regexp.invalid'],
        [/(\/)([dgimsuy]*)/, [{ token: 'regexp', bracket: '@close', next: '@pop' }, 'keyword.other']]
      ],

      regexrange: [
        [/-/, 'regexp.escape.control'],
        [/\^/, 'regexp.invalid'],
        [/@regexpesc/, 'regexp.escape'],
        [/[^\]]/, 'regexp'],
        [
          /\]/,
          {
            token: 'regexp.escape.control',
            next: '@pop',
            bracket: '@close'
          }
        ]
      ],

      string_double: [
        [/[^\\"]+/, 'string'],
        [/@escapes/, 'string.escape'],
        [/\\./, 'string.escape.invalid'],
        [/"/, 'string', '@pop']
      ],

      string_single: [
        [/[^\\']+/, 'string'],
        [/@escapes/, 'string.escape'],
        [/\\./, 'string.escape.invalid'],
        [/'/, 'string', '@pop']
      ],

      string_backtick: [
        [/\$\{/, { token: 'delimiter.bracket', next: '@bracketCounting' }],
        [/[^\\`$]+/, 'string'],
        [/@escapes/, 'string.escape'],
        [/\\./, 'string.escape.invalid'],
        [/`/, 'string', '@pop']
      ],

      bracketCounting: [
        [/\{/, 'delimiter.bracket', '@bracketCounting'],
        [/\}/, 'delimiter.bracket', '@pop'],
        { include: 'common' }
      ]
    }
  };

  // ---- javascript.ts
  const javascriptConf = typescriptConf;

  const javascriptLanguage = {
    // Set defaultToken to invalid to see what you do not tokenize yet
    defaultToken: 'invalid',
    tokenPostfix: '.js',

    keywords: [
      'break',
      'case',
      'catch',
      'class',
      'continue',
      'const',
      'constructor',
      'debugger',
      'default',
      'delete',
      'do',
      'else',
      'export',
      'extends',
      'false',
      'finally',
      'for',
      'from',
      'function',
      'get',
      'if',
      'import',
      'in',
      'instanceof',
      'let',
      'new',
      'null',
      'return',
      'set',
      'static',
      'super',
      'switch',
      'symbol',
      'this',
      'throw',
      'true',
      'try',
      'typeof',
      'undefined',
      'var',
      'void',
      'while',
      'with',
      'yield',
      'async',
      'await',
      'of'
    ],
    typeKeywords: [],

    operators: typescriptLanguage.operators,
    symbols: typescriptLanguage.symbols,
    escapes: typescriptLanguage.escapes,
    digits: typescriptLanguage.digits,
    octaldigits: typescriptLanguage.octaldigits,
    binarydigits: typescriptLanguage.binarydigits,
    hexdigits: typescriptLanguage.hexdigits,
    regexpctl: typescriptLanguage.regexpctl,
    regexpesc: typescriptLanguage.regexpesc,
    tokenizer: typescriptLanguage.tokenizer
  };

  // ---- css.ts
  const cssConf = {
    wordPattern: /(#?-?\d*\.\d\w*%?)|((::|[@#.!:])?[\w-?]+%?)|::|[@#.!:]/g,

    comments: {
      blockComment: ['/*', '*/']
    },

    brackets: [
      ['{', '}'],
      ['[', ']'],
      ['(', ')']
    ],

    autoClosingPairs: [
      { open: '{', close: '}', notIn: ['string', 'comment'] },
      { open: '[', close: ']', notIn: ['string', 'comment'] },
      { open: '(', close: ')', notIn: ['string', 'comment'] },
      { open: '"', close: '"', notIn: ['string', 'comment'] },
      { open: "'", close: "'", notIn: ['string', 'comment'] }
    ],

    surroundingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: '"', close: '"' },
      { open: "'", close: "'" }
    ],

    folding: {
      markers: {
        start: new RegExp('^\\s*\\/\\*\\s*#region\\b\\s*(.*?)\\s*\\*\\/'),
        end: new RegExp('^\\s*\\/\\*\\s*#endregion\\b.*\\*\\/')
      }
    }
  };

  const cssLanguage = {
    defaultToken: '',
    tokenPostfix: '.css',

    ws: '[ \t\n\r\f]*', // whitespaces (referenced in several rules)
    identifier:
      '-?-?([a-zA-Z]|(\\\\(([0-9a-fA-F]{1,6}\\s?)|[^[0-9a-fA-F])))([\\w\\-]|(\\\\(([0-9a-fA-F]{1,6}\\s?)|[^[0-9a-fA-F])))*',

    brackets: [
      { open: '{', close: '}', token: 'delimiter.bracket' },
      { open: '[', close: ']', token: 'delimiter.bracket' },
      { open: '(', close: ')', token: 'delimiter.parenthesis' },
      { open: '<', close: '>', token: 'delimiter.angle' }
    ],

    tokenizer: {
      root: [{ include: '@selector' }],

      selector: [
        { include: '@comments' },
        { include: '@import' },
        { include: '@strings' },
        [
          '[@](keyframes|-webkit-keyframes|-moz-keyframes|-o-keyframes)',
          { token: 'keyword', next: '@keyframedeclaration' }
        ],
        ['[@](page|content|font-face|-moz-document)', { token: 'keyword' }],
        ['[@](charset|namespace)', { token: 'keyword', next: '@declarationbody' }],
        [
          '(url-prefix)(\\()',
          ['attribute.value', { token: 'delimiter.parenthesis', next: '@urldeclaration' }]
        ],
        [
          '(url)(\\()',
          ['attribute.value', { token: 'delimiter.parenthesis', next: '@urldeclaration' }]
        ],
        { include: '@selectorname' },
        ['[\\*]', 'tag'], // selector symbols
        ['[>\\+,]', 'delimiter'], // selector operators
        ['\\[', { token: 'delimiter.bracket', next: '@selectorattribute' }],
        ['{', { token: 'delimiter.bracket', next: '@selectorbody' }]
      ],

      selectorbody: [
        { include: '@comments' },
        ['[*_]?@identifier@ws:(?=(\\s|\\d|[^{;}]*[;}]))', 'attribute.name', '@rulevalue'], // rule definition: to distinguish from a nested selector check for whitespace, number or a semicolon
        ['}', { token: 'delimiter.bracket', next: '@pop' }]
      ],

      selectorname: [
        ['(\\.|#(?=[^{])|%|(@identifier)|:)+', 'tag'] // selector (.foo, div, ...)
      ],

      selectorattribute: [{ include: '@term' }, [']', { token: 'delimiter.bracket', next: '@pop' }]],

      term: [
        { include: '@comments' },
        [
          '(url-prefix)(\\()',
          ['attribute.value', { token: 'delimiter.parenthesis', next: '@urldeclaration' }]
        ],
        [
          '(url)(\\()',
          ['attribute.value', { token: 'delimiter.parenthesis', next: '@urldeclaration' }]
        ],
        { include: '@functioninvocation' },
        { include: '@numbers' },
        { include: '@name' },
        { include: '@strings' },
        ['([<>=\\+\\-\\*\\/\\^\\|\\~,])', 'delimiter'],
        [',', 'delimiter']
      ],

      rulevalue: [
        { include: '@comments' },
        { include: '@strings' },
        { include: '@term' },
        ['!important', 'keyword'],
        [';', 'delimiter', '@pop'],
        ['(?=})', { token: '', next: '@pop' }] // missing semicolon
      ],

      warndebug: [['[@](warn|debug)', { token: 'keyword', next: '@declarationbody' }]],

      import: [['[@](import)', { token: 'keyword', next: '@declarationbody' }]],

      urldeclaration: [
        { include: '@strings' },
        ['[^)\r\n]+', 'string'],
        ['\\)', { token: 'delimiter.parenthesis', next: '@pop' }]
      ],

      parenthizedterm: [
        { include: '@term' },
        ['\\)', { token: 'delimiter.parenthesis', next: '@pop' }]
      ],

      declarationbody: [
        { include: '@term' },
        [';', 'delimiter', '@pop'],
        ['(?=})', { token: '', next: '@pop' }] // missing semicolon
      ],

      comments: [
        ['\\/\\*', 'comment', '@comment'],
        ['\\/\\/+.*', 'comment']
      ],

      comment: [
        ['\\*\\/', 'comment', '@pop'],
        [/[^*/]+/, 'comment'],
        [/./, 'comment']
      ],

      name: [['@identifier', 'attribute.value']],

      numbers: [
        ['-?(\\d*\\.)?\\d+([eE][\\-+]?\\d+)?', { token: 'attribute.value.number', next: '@units' }],
        ['#[0-9a-fA-F_]+(?!\\w)', 'attribute.value.hex']
      ],

      units: [
        [
          '(em|ex|ch|rem|fr|vmin|vmax|vw|vh|vm|cm|mm|in|px|pt|pc|deg|grad|rad|turn|s|ms|Hz|kHz|%)?',
          'attribute.value.unit',
          '@pop'
        ]
      ],

      keyframedeclaration: [
        ['@identifier', 'attribute.value'],
        ['{', { token: 'delimiter.bracket', switchTo: '@keyframebody' }]
      ],

      keyframebody: [
        { include: '@term' },
        ['{', { token: 'delimiter.bracket', next: '@selectorbody' }],
        ['}', { token: 'delimiter.bracket', next: '@pop' }]
      ],

      functioninvocation: [
        ['@identifier\\(', { token: 'attribute.value', next: '@functionarguments' }]
      ],

      functionarguments: [
        ['\\$@identifier@ws:', 'attribute.name'],
        ['[,]', 'delimiter'],
        { include: '@term' },
        ['\\)', { token: 'attribute.value', next: '@pop' }]
      ],

      strings: [
        ['~?"', { token: 'string', next: '@stringenddoublequote' }],
        ["~?'", { token: 'string', next: '@stringendquote' }]
      ],

      stringenddoublequote: [
        ['\\\\.', 'string'],
        ['"', { token: 'string', next: '@pop' }],
        [/[^\\"]+/, 'string'],
        ['.', 'string']
      ],

      stringendquote: [
        ['\\\\.', 'string'],
        ["'", { token: 'string', next: '@pop' }],
        [/[^\\']+/, 'string'],
        ['.', 'string']
      ]
    }
  };

  // ---- html.ts
  const EMPTY_ELEMENTS = [
    'area',
    'base',
    'br',
    'col',
    'embed',
    'hr',
    'img',
    'input',
    'keygen',
    'link',
    'menuitem',
    'meta',
    'param',
    'source',
    'track',
    'wbr'
  ];

  const htmlConf = {
    wordPattern: /(-?\d*\.\d\w*)|([^\`\~\!\@\$\^\&\*\(\)\=\+\[\{\]\}\\\|\;\:\'\"\,\.\<\>\/\s]+)/g,

    comments: {
      blockComment: ['<!--', '-->']
    },

    brackets: [
      ['<!--', '-->'],
      ['<', '>'],
      ['{', '}'],
      ['(', ')']
    ],

    autoClosingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: '"', close: '"' },
      { open: "'", close: "'" }
    ],

    surroundingPairs: [
      { open: '"', close: '"' },
      { open: "'", close: "'" },
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: '<', close: '>' }
    ],

    onEnterRules: [
      {
        beforeText: new RegExp(
          `<(?!(?:${EMPTY_ELEMENTS.join('|')}))([_:\\w][_:\\w-.\\d]*)([^/>]*(?!/)>)[^<]*$`,
          'i'
        ),
        afterText: /^<\/([_:\w][_:\w-.\d]*)\s*>$/i,
        action: {
          indentAction: monaco.languages.IndentAction.IndentOutdent
        }
      },
      {
        beforeText: new RegExp(
          `<(?!(?:${EMPTY_ELEMENTS.join('|')}))(\\w[\\w\\d]*)([^/>]*(?!/)>)[^<]*$`,
          'i'
        ),
        action: { indentAction: monaco.languages.IndentAction.Indent }
      }
    ],

    folding: {
      markers: {
        start: new RegExp('^\\s*<!--\\s*#region\\b.*-->'),
        end: new RegExp('^\\s*<!--\\s*#endregion\\b.*-->')
      }
    }
  };

  const htmlLanguage = {
    defaultToken: '',
    tokenPostfix: '.html',
    ignoreCase: true,

    // The main tokenizer for our languages
    tokenizer: {
      root: [
        [/<!DOCTYPE/, 'metatag', '@doctype'],
        [/<!--/, 'comment', '@comment'],
        [/(<)((?:[\w\-]+:)?[\w\-]+)(\s*)(\/>)/, ['delimiter', 'tag', '', 'delimiter']],
        [/(<)(script)/, ['delimiter', { token: 'tag', next: '@script' }]],
        [/(<)(style)/, ['delimiter', { token: 'tag', next: '@style' }]],
        [/(<)((?:[\w\-]+:)?[\w\-]+)/, ['delimiter', { token: 'tag', next: '@otherTag' }]],
        [/(<\/)((?:[\w\-]+:)?[\w\-]+)/, ['delimiter', { token: 'tag', next: '@otherTag' }]],
        [/</, 'delimiter'],
        [/[^<]+/] // text
      ],

      doctype: [
        [/[^>]+/, 'metatag.content'],
        [/>/, 'metatag', '@pop']
      ],

      comment: [
        [/-->/, 'comment', '@pop'],
        [/[^-]+/, 'comment.content'],
        [/./, 'comment.content']
      ],

      otherTag: [
        [/\/?>/, 'delimiter', '@pop'],
        [/"([^"]*)"/, 'attribute.value'],
        [/'([^']*)'/, 'attribute.value'],
        [/[\w\-]+/, 'attribute.name'],
        [/=/, 'delimiter'],
        [/[ \t\r\n]+/] // whitespace
      ],

      // -- BEGIN <script> tags handling

      // After <script
      script: [
        [/type/, 'attribute.name', '@scriptAfterType'],
        [/"([^"]*)"/, 'attribute.value'],
        [/'([^']*)'/, 'attribute.value'],
        [/[\w\-]+/, 'attribute.name'],
        [/=/, 'delimiter'],
        [
          />/,
          {
            token: 'delimiter',
            next: '@scriptEmbedded',
            nextEmbedded: 'text/javascript'
          }
        ],
        [/[ \t\r\n]+/], // whitespace
        [/(<\/)(script\s*)(>)/, ['delimiter', 'tag', { token: 'delimiter', next: '@pop' }]]
      ],

      // After <script ... type
      scriptAfterType: [
        [/=/, 'delimiter', '@scriptAfterTypeEquals'],
        [
          />/,
          {
            token: 'delimiter',
            next: '@scriptEmbedded',
            nextEmbedded: 'text/javascript'
          }
        ], // cover invalid e.g. <script type>
        [/[ \t\r\n]+/], // whitespace
        [/<\/script\s*>/, { token: '@rematch', next: '@pop' }]
      ],

      // After <script ... type =
      scriptAfterTypeEquals: [
        [
          /"module"/,
          {
            token: 'attribute.value',
            switchTo: '@scriptWithCustomType.text/javascript'
          }
        ],
        [
          /'module'/,
          {
            token: 'attribute.value',
            switchTo: '@scriptWithCustomType.text/javascript'
          }
        ],
        [
          /"([^"]*)"/,
          {
            token: 'attribute.value',
            switchTo: '@scriptWithCustomType.$1'
          }
        ],
        [
          /'([^']*)'/,
          {
            token: 'attribute.value',
            switchTo: '@scriptWithCustomType.$1'
          }
        ],
        [
          />/,
          {
            token: 'delimiter',
            next: '@scriptEmbedded',
            nextEmbedded: 'text/javascript'
          }
        ], // cover invalid e.g. <script type=>
        [/[ \t\r\n]+/], // whitespace
        [/<\/script\s*>/, { token: '@rematch', next: '@pop' }]
      ],

      // After <script ... type = $S2
      scriptWithCustomType: [
        [
          />/,
          {
            token: 'delimiter',
            next: '@scriptEmbedded.$S2',
            nextEmbedded: '$S2'
          }
        ],
        [/"([^"]*)"/, 'attribute.value'],
        [/'([^']*)'/, 'attribute.value'],
        [/[\w\-]+/, 'attribute.name'],
        [/=/, 'delimiter'],
        [/[ \t\r\n]+/], // whitespace
        [/<\/script\s*>/, { token: '@rematch', next: '@pop' }]
      ],

      scriptEmbedded: [
        [/<\/script/, { token: '@rematch', next: '@pop', nextEmbedded: '@pop' }],
        [/[^<]+/, '']
      ],

      // -- END <script> tags handling

      // -- BEGIN <style> tags handling

      // After <style
      style: [
        [/type/, 'attribute.name', '@styleAfterType'],
        [/"([^"]*)"/, 'attribute.value'],
        [/'([^']*)'/, 'attribute.value'],
        [/[\w\-]+/, 'attribute.name'],
        [/=/, 'delimiter'],
        [
          />/,
          {
            token: 'delimiter',
            next: '@styleEmbedded',
            nextEmbedded: 'text/css'
          }
        ],
        [/[ \t\r\n]+/], // whitespace
        [/(<\/)(style\s*)(>)/, ['delimiter', 'tag', { token: 'delimiter', next: '@pop' }]]
      ],

      // After <style ... type
      styleAfterType: [
        [/=/, 'delimiter', '@styleAfterTypeEquals'],
        [
          />/,
          {
            token: 'delimiter',
            next: '@styleEmbedded',
            nextEmbedded: 'text/css'
          }
        ], // cover invalid e.g. <style type>
        [/[ \t\r\n]+/], // whitespace
        [/<\/style\s*>/, { token: '@rematch', next: '@pop' }]
      ],

      // After <style ... type =
      styleAfterTypeEquals: [
        [
          /"([^"]*)"/,
          {
            token: 'attribute.value',
            switchTo: '@styleWithCustomType.$1'
          }
        ],
        [
          /'([^']*)'/,
          {
            token: 'attribute.value',
            switchTo: '@styleWithCustomType.$1'
          }
        ],
        [
          />/,
          {
            token: 'delimiter',
            next: '@styleEmbedded',
            nextEmbedded: 'text/css'
          }
        ], // cover invalid e.g. <style type=>
        [/[ \t\r\n]+/], // whitespace
        [/<\/style\s*>/, { token: '@rematch', next: '@pop' }]
      ],

      // After <style ... type = $S2
      styleWithCustomType: [
        [
          />/,
          {
            token: 'delimiter',
            next: '@styleEmbedded.$S2',
            nextEmbedded: '$S2'
          }
        ],
        [/"([^"]*)"/, 'attribute.value'],
        [/'([^']*)'/, 'attribute.value'],
        [/[\w\-]+/, 'attribute.name'],
        [/=/, 'delimiter'],
        [/[ \t\r\n]+/], // whitespace
        [/<\/style\s*>/, { token: '@rematch', next: '@pop' }]
      ],

      styleEmbedded: [
        [/<\/style/, { token: '@rematch', next: '@pop', nextEmbedded: '@pop' }],
        [/[^<]+/, '']
      ]

      // -- END <style> tags handling
    }
  };

  // TESTED WITH:

  // <!DOCTYPE html>
  // <html>
  // <head>
  //   <title>Monarch Workbench</title>
  //   <meta http-equiv="X-UA-Compatible" content="IE=edge" />
  //   <!----
  //   -- -- -- a comment -- -- --
  //   ---->
  //   <style bah="bah">
  //     body { font-family: Consolas; } /* nice */
  //   </style>
  // </head
  // >
  // a = "asd"
  // <body>
  //   <br/>
  //   <div
  //   class
  //   =
  //   "test"
  //   >
  //     <script>
  //       function() {
  //         alert("hi </ script>"); // javascript
  //       };
  //     </script>
  //     <script
  //   bah="asdfg"
  //   type="text/css"
  //   >
  //   .bar { text-decoration: underline; }
  //     </script>
  //   </div>
  // </body>
  // </html>

  // As VS Code's Dark+ and Light+ do: control flow and calls get their own colors in JavaScript.
  const word = /#?[a-z_$][\w$]*/;
  javascriptLanguage.controlKeywords = ['break', 'case', 'catch', 'continue', 'default', 'do', 'else', 'finally',
    'for', 'if', 'return', 'switch', 'throw', 'try', 'while', 'await', 'yield'];
  const words = token => ({cases: {'@controlKeywords': 'keyword.control', '@keywords': 'keyword', '@default': token}});
  javascriptLanguage.tokenizer = {...javascriptLanguage.tokenizer, common: [
    [new RegExp(word.source + '(?=\\s*\\()'), words('function.call')],
    [word, words('identifier')],
    ...javascriptLanguage.tokenizer.common.slice(1)
  ]};

  // Monaco's CSS reads @media and its kin as selectors; they are at-rules, as VS Code colors them.
  cssLanguage.tokenizer = {...cssLanguage.tokenizer, selector: [
    ['[@](media|supports|layer|container|property|counter-style)\\b', 'keyword'],
    ...cssLanguage.tokenizer.selector
  ]};

  // HTML's <script> and <style> bodies find these two by MIME type.
  const register = (id, extensions, aliases, mimetypes, conf, language) => {
    monaco.languages.register({id, extensions, aliases, mimetypes});
    monaco.languages.setLanguageConfiguration(id, conf);
    monaco.languages.setMonarchTokensProvider(id, language);
  };
  register('javascript', ['.js', '.mjs', '.cjs', '.jsx'], ['JavaScript', 'javascript', 'js'], ['text/javascript'],
    javascriptConf, javascriptLanguage);
  register('css', ['.css'], ['CSS', 'css'], ['text/css'], cssConf, cssLanguage);
  register('html', ['.html', '.htm'], ['HTML', 'htm', 'html', 'xhtml'], ['text/html'], htmlConf, htmlLanguage);

  // Markdown notes kept beside a sketch (README.md): headings, emphasis, code, links, quotes and lists,
  // colored with the token names the sketch palette already themes. Written for MCU Flasher.
  register('markdown', ['.md', '.markdown'], ['Markdown', 'markdown', 'md'], ['text/markdown'], {
    comments: {blockComment: ['<!--', '-->']},
    brackets: [['[', ']'], ['(', ')']],
    autoClosingPairs: [{open: '[', close: ']'}, {open: '(', close: ')'}, {open: '`', close: '`'}],
    surroundingPairs: [{open: '*', close: '*'}, {open: '_', close: '_'}, {open: '`', close: '`'},
                       {open: '[', close: ']'}, {open: '(', close: ')'}],
  }, {
    defaultToken: '',
    tokenizer: {
      root: [
        [/^\s*(```|~~~).*$/, {token: 'string', next: '@fence'}],
        [/^\s{0,3}#{1,6}(\s.*)?$/, 'keyword'],
        [/^\s{0,3}>.*$/, 'comment'],
        [/^\s{0,3}(?:[-*_]\s*){3,}$/, 'delimiter'],
        [/^\s*(?:[-*+]|\d+[.)])(?=\s)/, 'operator'],
        {include: '@inline'},
      ],
      inline: [
        [/<!--/, {token: 'comment', next: '@htmlComment'}],
        [/`[^`]+`/, 'string'],
        [/\*\*[^*]+\*\*/, 'function'],
        [/__[^_]+__/, 'function'],
        [/\*[^*\s][^*]*\*/, 'constant'],
        [/!?\[[^\]]*\]\([^)]*\)/, 'type'],
        [/<https?:\/\/[^>\s]+>|https?:\/\/[^\s)]+/, 'string.escape'],
        [/[^`*_!\[<h]+/, ''],
        [/./, ''],
      ],
      fence: [
        [/^\s*(```|~~~)\s*$/, {token: 'string', next: '@pop'}],
        [/.*$/, 'string'],
      ],
      htmlComment: [
        [/-->/, {token: 'comment', next: '@pop'}],
        [/[^-]+|-/, 'comment'],
      ],
    },
  });

  // AVR assembly for PLC sketches (.S, run through GCC's preprocessor first): instructions, branches,
  // registers, assembler directives, labels, preprocessor lines, numbers and comments, colored with the
  // token names the sketch palette already themes. Written for MCU Flasher.
  const bothCases = names => names.flatMap(name => [name, name.toUpperCase()]);
  const avrBranches = bothCases(['rjmp', 'ijmp', 'eijmp', 'jmp', 'rcall', 'icall', 'eicall', 'call', 'ret',
    'reti', 'cpse', 'sbrc', 'sbrs', 'sbic', 'sbis', 'brbs', 'brbc', 'breq', 'brne', 'brcs', 'brcc', 'brsh',
    'brlo', 'brmi', 'brpl', 'brge', 'brlt', 'brhs', 'brhc', 'brts', 'brtc', 'brvs', 'brvc', 'brie', 'brid']);
  const avrInstructions = bothCases(['add', 'adc', 'adiw', 'sub', 'subi', 'sbc', 'sbci', 'sbiw', 'and', 'andi',
    'or', 'ori', 'eor', 'com', 'neg', 'sbr', 'cbr', 'inc', 'dec', 'tst', 'clr', 'ser', 'mul', 'muls', 'mulsu',
    'fmul', 'fmuls', 'fmulsu', 'cp', 'cpc', 'cpi', 'mov', 'movw', 'ldi', 'lds', 'ld', 'ldd', 'sts', 'st', 'std',
    'lpm', 'elpm', 'spm', 'in', 'out', 'push', 'pop', 'lsl', 'lsr', 'rol', 'ror', 'asr', 'swap', 'bset', 'bclr',
    'sbi', 'cbi', 'bst', 'bld', 'sec', 'clc', 'sen', 'cln', 'sez', 'clz', 'sei', 'cli', 'ses', 'cls', 'sev',
    'clv', 'set', 'clt', 'seh', 'clh', 'nop', 'sleep', 'wdr', 'break', 'des', 'xch', 'las', 'lac', 'lat']);
  register('asm', ['.S', '.s', '.asm'], ['Assembly', 'asm', 'AVR assembly'], ['text/x-asm'], {
    comments: {lineComment: ';', blockComment: ['/*', '*/']},
    brackets: [['(', ')'], ['[', ']']],
    autoClosingPairs: [{open: '(', close: ')'}, {open: '[', close: ']'}, {open: '"', close: '"'}],
    surroundingPairs: [{open: '(', close: ')'}, {open: '[', close: ']'}, {open: '"', close: '"'}],
  }, {
    defaultToken: '',
    branches: avrBranches,
    instructions: avrInstructions,
    tokenizer: {
      root: [
        [/(^\s*#\s*include)(\s*)(<[^>]*>|"[^"]*")/, ['keyword.directive.include', '', 'string']],
        [/^\s*#\s*[a-zA-Z_]+/, 'keyword.directive'],
        [/(^\s*)([a-zA-Z_.$][\w.$]*|\d+)(:)/, ['', 'function', 'delimiter']],
        [/\.[a-zA-Z_]\w*/, 'keyword.directive'],
        [/;.*$/, 'comment'],
        [/\/\/.*$/, 'comment'],
        [/\/\*/, {token: 'comment', next: '@blockComment'}],
        [/[rR](?:[12]?\d|3[01])\b/, 'constant'],
        [/[XYZ][LH]?\b/, 'constant'],
        [/\d+[bf]\b/, 'function'],
        [/0[xX][0-9a-fA-F]+|\$[0-9a-fA-F]+\b/, 'number.hex'],
        [/0[bB][01]+/, 'number.binary'],
        [/\d+/, 'number'],
        [/[a-zA-Z_$][\w$]*(?=\s*\()/, 'function'],
        [/[a-zA-Z_$][\w$]*/, {cases: {
          '@branches': 'keyword.control', '@instructions': 'keyword',
          '[A-Z_][A-Z0-9_]+': 'constant', '@default': 'identifier'
        }}],
        [/"(?:[^"\\]|\\.)*"/, 'string'],
        [/'(?:[^'\\]|\\.)'/, 'string'],
        [/[+\-*\/%&|^~<>!=]+/, 'operator'],
        [/[(),\[\]]/, 'delimiter'],
        [/\s+/, ''],
      ],
      blockComment: [
        [/\*\//, {token: 'comment', next: '@pop'}],
        [/[^*]+|\*/, 'comment'],
      ],
    },
  });

  // JSON in a sketch's data/ folder: keys, strings, numbers and literals. Written for MCU Flasher.
  register('json', ['.json'], ['JSON', 'json'], ['application/json'], {
    brackets: [['{', '}'], ['[', ']']],
    autoClosingPairs: [{open: '{', close: '}'}, {open: '[', close: ']'}, {open: '"', close: '"'}],
  }, {
    defaultToken: '',
    tokenizer: {
      root: [
        [/"(?:[^"\\]|\\.)*"(?=\s*:)/, 'type'],
        [/"(?:[^"\\]|\\.)*"/, 'string'],
        [/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/, 'number'],
        [/(?:true|false|null)\b/, 'constant'],
        [/[{}\[\]]/, 'delimiter.bracket'],
        [/[,:]/, 'delimiter'],
        [/\s+/, ''],
      ],
    },
  });

  // INI files such as platformio.ini: sections, keys, values, ${...} references and comments.
  // Written for MCU Flasher.
  register('ini', ['.ini', '.cfg'], ['INI', 'ini'], ['text/x-ini'], {
    comments: {lineComment: ';'},
    brackets: [['[', ']']],
  }, {
    defaultToken: '',
    tokenizer: {
      root: [
        [/^\s*[;#].*$/, 'comment'],
        [/^\s*\[[^\]]*\]/, 'type'],
        [/(^\s*)([^=;#\s][^=;#]*?)(\s*)(=)/, ['', 'function', '', 'delimiter']],
        [/\s[;#].*$/, 'comment'],
        [/\$\{[^}]*\}/, 'keyword.directive'],
        [/"(?:[^"\\]|\\.)*"|'[^']*'/, 'string'],
        [/(?:true|false|yes|no|on|off)\b/, 'constant'],
        [/\d+(?:\.\d+)?\b/, 'number'],
        [/[^\s;#"'$]+/, 'string'],
        [/\s+|./, ''],
      ],
    },
  });
})();
