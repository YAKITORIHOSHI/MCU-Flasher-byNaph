package com.platformio.mcuflasher.sketches;

import io.noties.prism4j.Prism4j;
import io.noties.prism4j.annotations.PrismBundle;

@PrismBundle(
    include = {"c", "cpp", "clike", "markup", "css", "javascript", "json", "markdown"},
    grammarLocatorClassName = ".SketchGrammarLocator"
)
public final class SketchGrammar {
    private SketchGrammar() {}

    public static Prism4j tokenizer() {
        return new Prism4j(new SketchGrammarLocator());
    }
}
