#!/bin/bash
# Builds dist/STK-BUDDY-PRO.apk with the tools in .tools
cd "$(dirname "$0")" && R=$(pwd -W)
export JAVA_HOME="$R/.tools/jdk/$(ls .tools/jdk)" ANDROID_HOME="$R/.tools/sdk" GRADLE_USER_HOME="$R/.tools/gradle-home"
# Java needs a short temp path here, or Gradle fails with "Unable to establish loopback connection"
mkdir -p .tools/tmp
export TMP="$R/.tools/tmp" TEMP="$R/.tools/tmp" JAVA_TOOL_OPTIONS="-Djdk.net.unixdomain.tmpdir=$R/.tools/tmp"
.tools/gradle/gradle-8.9/bin/gradle -p android assembleRelease --console=plain -q || exit 1
mkdir -p dist && cp android/app/build/outputs/apk/release/app-release.apk dist/STK-BUDDY-PRO.apk && ls -l dist
