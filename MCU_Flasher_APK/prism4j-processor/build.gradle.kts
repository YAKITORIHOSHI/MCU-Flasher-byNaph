plugins {
    java
}

dependencies {
    implementation(libs.prism4j.bundler)
}

tasks.compileJava {
    options.release.set(17)
}
