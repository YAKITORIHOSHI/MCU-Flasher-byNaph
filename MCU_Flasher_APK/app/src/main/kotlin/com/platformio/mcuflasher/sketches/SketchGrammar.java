package com.platformio.mcuflasher.sketches;

import static java.util.regex.Pattern.CASE_INSENSITIVE;
import static java.util.regex.Pattern.MULTILINE;
import static java.util.regex.Pattern.compile;
import static io.noties.prism4j.Prism4j.pattern;
import static io.noties.prism4j.Prism4j.token;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

import io.noties.prism4j.GrammarLocator;
import io.noties.prism4j.GrammarUtils;
import io.noties.prism4j.Prism4j;
import io.noties.prism4j.annotations.PrismBundle;

@PrismBundle(
    include = {"c", "cpp", "clike", "markup", "css", "javascript", "json", "markdown", "python"},
    grammarLocatorClassName = ".SketchGrammarLocator"
)
public final class SketchGrammar {
    /** C sources (.c), with AVR registers, macros and C types colored. */
    public static final String SKETCH_C = "sketch-c";
    /** Arduino C++ (.ino, .cpp, .h, .hpp), with registers, constants, Arduino types and objects colored. */
    public static final String SKETCH_CPP = "sketch-cpp";
    /** AVR assembly (.S): instructions, registers, labels, assembler directives and the C preprocessor. */
    public static final String AVR_ASM = "avrasm";

    private SketchGrammar() {}

    public static Prism4j tokenizer() {
        return new Prism4j(new SketchLocator(new SketchGrammarLocator()));
    }

    /** The bundled Prism4j grammars plus the sketch grammars built on them. */
    private static final class SketchLocator implements GrammarLocator {
        private final GrammarLocator bundled;
        private final Map<String, Prism4j.Grammar> built = new HashMap<>();

        SketchLocator(GrammarLocator bundled) {
            this.bundled = bundled;
        }

        @Override
        public synchronized Prism4j.Grammar grammar(Prism4j prism4j, String language) {
            switch (language) {
                case SKETCH_C:
                case SKETCH_CPP:
                case AVR_ASM: {
                    Prism4j.Grammar grammar = built.get(language);
                    if (grammar == null) {
                        grammar = build(prism4j, language);
                        built.put(language, grammar);
                    }
                    return grammar;
                }
                default: {
                    final Prism4j.Grammar grammar = bundled.grammar(prism4j, language);
                    if ("css".equals(language) && grammar != null && cssExtended.add(grammar)) extendCss(grammar);
                    return grammar;
                }
            }
        }

        private final Set<Prism4j.Grammar> cssExtended =
            java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<Prism4j.Grammar, Boolean>());

        /** Numbers with their units and #hex colors, which VS Code colors in CSS values (style.css and <style>). */
        private static void extendCss(Prism4j.Grammar css) {
            try {
                GrammarUtils.insertBeforeToken(css, "punctuation",
                    token("hexcode", pattern(compile("#[\\da-f]{3,8}\\b", CASE_INSENSITIVE))),
                    token("number", pattern(compile("(?<![\\w-])-?(?:\\d+\\.?\\d*|\\.\\d+)(?:%|[a-z]+\\b)?", CASE_INSENSITIVE)))
                );
            } catch (RuntimeException ignored) {
                // Plain values stay one color.
            }
        }

        @Override
        public Set<String> languages() {
            final Set<String> languages = new HashSet<>(bundled.languages());
            languages.add(SKETCH_C);
            languages.add(SKETCH_CPP);
            languages.add(AVR_ASM);
            return languages;
        }

        private static Prism4j.Grammar build(Prism4j prism4j, String language) {
            if (AVR_ASM.equals(language)) return avrAssembly();
            final Prism4j.Grammar base = prism4j.grammar(SKETCH_C.equals(language) ? "c" : "cpp");
            final Prism4j.Grammar grammar = base == null ? Prism4j.grammar(language, new java.util.ArrayList<Prism4j.Token>()) : GrammarUtils.clone(base);
            // Ahead of numbers, so ISR( and F( stay functions while DDRB, PB5 and uint8_t take their own colors.
            GrammarUtils.insertBeforeToken(grammar, "number",
                token("sketch-type", pattern(compile(SKETCH_C.equals(language)
                    ? "\\b(?:[a-z_]\\w*_t|FILE)\\b"
                    : "\\b(?:[a-z_]\\w*_t|byte|word|boolean|String|Serial[1-3]?|Wire|SPI|WiFi|WiFiClient|WiFiServer|WebServer|ArduinoOTA|EEPROM|Preferences|SPIFFS|LittleFS|ESP|IPAddress)\\b"))),
                token("sketch-constant", pattern(compile("\\b[A-Z_][A-Z0-9_]*[A-Z][A-Z0-9_]*\\b")))
            );
            // In `#define LED_PIN 13` only `#define` takes the directive color, as in Arduino IDE; names and values
            // take their own.
            try {
                final Prism4j.Token macro = GrammarUtils.findToken(grammar, "macro");
                final Prism4j.Grammar inside = macro == null ? null : macro.patterns().get(0).inside();
                if (inside != null) {
                    inside.tokens().add(token("comment", pattern(compile("//.*|/\\*[\\s\\S]*?\\*/"), false, true)));
                    inside.tokens().add(token("sketch-constant", pattern(compile("\\b[A-Z_][A-Z0-9_]*[A-Z][A-Z0-9_]*\\b"))));
                    inside.tokens().add(token("number", pattern(compile("(?:\\b0x[\\da-f]+|\\b0b[01]+|(?:\\b\\d+\\.?\\d*|\\B\\.\\d+)(?:e[+-]?\\d+)?)[ful]*", CASE_INSENSITIVE))));
                    inside.tokens().add(token("function", pattern(compile("\\b[a-z_]\\w*(?=\\()", CASE_INSENSITIVE))));
                    inside.tokens().add(token("macro-name", pattern(compile("\\b[a-z_]\\w*\\b", CASE_INSENSITIVE))));
                    inside.tokens().add(token("operator", pattern(compile("[-+*/%&|^~!<>=?:]+"))));
                    inside.tokens().add(token("punctuation", pattern(compile("[(){}\\[\\],;]"))));
                }
            } catch (RuntimeException ignored) {
                // The whole line keeps the directive color.
            }
            return grammar;
        }

        private static Prism4j.Grammar avrAssembly() {
            final String mnemonics = "adc|add|adiw|and|andi|asr|bclr|bld|brbc|brbs|brcc|brcs|break|breq|brge|brhc|brhs|brid|"
                + "brie|brlo|brlt|brmi|brne|brpl|brsh|brtc|brts|brvc|brvs|bset|bst|call|cbi|cbr|clc|clh|cli|cln|clr|cls|"
                + "clt|clv|clz|com|cp|cpc|cpi|cpse|dec|des|eicall|eijmp|elpm|eor|fmul|fmuls|fmulsu|icall|ijmp|in|inc|jmp|"
                + "lac|las|lat|ld|ldd|ldi|lds|lpm|lsl|lsr|mov|movw|mul|muls|mulsu|neg|nop|or|ori|out|pop|push|rcall|ret|"
                + "reti|rjmp|rol|ror|sbc|sbci|sbi|sbic|sbis|sbiw|sbr|sbrc|sbrs|sec|seh|sei|sen|ser|ses|set|sev|sez|sleep|"
                + "spm|st|std|sts|sub|subi|swap|tst|wdr|xch";
            return Prism4j.grammar(AVR_ASM,
                token("comment", pattern(compile(";.*|//.*|/\\*[\\s\\S]*?\\*/"), false, true)),
                token("string", pattern(compile("\"(?:\\\\.|[^\"\\\\\\r\\n])*\"|'(?:\\\\.|[^'\\\\\\r\\n])'"), false, true)),
                token("macro", pattern(
                    compile("(^[ \\t]*)#[ \\t]*[a-z]+.*", CASE_INSENSITIVE | MULTILINE),
                    true,
                    false,
                    null,
                    Prism4j.grammar("inside",
                        token("string", pattern(compile("(#[ \\t]*include[ \\t]*)(?:<[^>\\r\\n]+>|\"[^\"\\r\\n]+\")"), true)),
                        token("directive", pattern(compile("(#[ \\t]*)\\b[a-z]+\\b", CASE_INSENSITIVE), true))
                    )
                )),
                token("label", pattern(compile("(^[ \\t]*)[A-Za-z_.$][\\w.$]*:", MULTILINE), true)),
                token("directive", pattern(compile("(^|[ \\t])\\.[A-Za-z_]\\w*", MULTILINE), true)),
                token("keyword", pattern(compile("(^[ \\t]*)(?:" + mnemonics + ")\\b", CASE_INSENSITIVE | MULTILINE), true)),
                token("function", pattern(compile("\\b(?:lo8|hi8|hh8|hhi8|hlo8|pm|gs|pm_lo8|pm_hi8|pm_hh8|_SFR_IO_ADDR|_SFR_MEM_ADDR|_BV)(?=[ \\t]*\\()"))),
                token("register", pattern(compile("\\b(?:[rR](?:3[01]|[12]?\\d)|[XYZ]|SREG|SPH|SPL|SP|RAMP[XYZD]|EIND)\\b"))),
                token("sketch-constant", pattern(compile("\\b[A-Z_][A-Z0-9_]*[A-Z][A-Z0-9_]*\\b"))),
                token("number", pattern(compile("(?:\\b0x[\\da-f]+|\\b0b[01]+|\\$[\\da-f]+|\\b\\d+)\\b", CASE_INSENSITIVE))),
                token("operator", pattern(compile("<<|>>|[-+*/%&|^~!<>=]")))
            );
        }
    }
}
