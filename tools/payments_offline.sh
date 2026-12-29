#!/usr/bin/env bash
# Build/test/run payments-svc WITHOUT Maven Central (offline sandboxes).
# Uses Jackson + JUnit jars from a local directory instead of ~/.m2.
#   tools/payments_offline.sh test     compile + run JUnit
#   tools/payments_offline.sh run      compile + start the server on :8081 (foreground)
#   tools/payments_offline.sh classpath   print the runtime classpath
# Override the jar folder with JARS_DIR=/path/to/jars. CI uses Maven (make unit-java) instead.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SVC="$ROOT/services/payments-svc"
JARS_DIR="${JARS_DIR:-$(ls -d /opt/gradle-*/lib 2>/dev/null | head -1)}"
OUT="$SVC/target/offline"
jar() { ls "$JARS_DIR"/$1-[0-9]*.jar | head -1; }
RUNTIME_CP="$(jar jackson-databind):$(jar jackson-core):$(jar jackson-annotations):$(jar jackson-datatype-jsr310)"
TEST_CP="$RUNTIME_CP:$(jar junit):$(jar hamcrest-core)"

compile() {
  mkdir -p "$OUT/main" "$OUT/test"
  javac --release 17 -d "$OUT/main" -cp "$RUNTIME_CP" $(find "$SVC/src/main/java" -name '*.java')
}

case "${1:-test}" in
  classpath) compile; echo "$OUT/main:$RUNTIME_CP" ;;
  test)
    compile
    javac --release 17 -d "$OUT/test" -cp "$OUT/main:$TEST_CP" $(find "$SVC/src/test/java" -name '*.java')
    java -cp "$OUT/main:$OUT/test:$TEST_CP" org.junit.runner.JUnitCore lab.loanops.payments.LedgerTest ;;
  run) compile; exec java -cp "$OUT/main:$RUNTIME_CP" lab.loanops.payments.PaymentsServer ;;
  *) echo "usage: $0 test|run|classpath" >&2; exit 2 ;;
esac
