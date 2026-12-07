package com.platformio.mcuflasher.processor;

import io.noties.prism4j.bundler.PrismBundler;
import javax.lang.model.SourceVersion;

/** Runs Prism4j's grammar generator at the app's Java 17 source level. */
public final class Java17PrismBundler extends PrismBundler {
    @Override
    public SourceVersion getSupportedSourceVersion() {
        return SourceVersion.RELEASE_17;
    }
}
