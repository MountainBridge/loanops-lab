"""Run generated + existing tests inside the scratch workspace and return one row per test.

  run_pytest  - origination-svc (always available)
  run_junit   - payments-svc. Two ways, same result rows:
                  * maven:   `mvn -q -B test` + surefire XML (CI, any machine that reaches Maven Central)
                  * offline: javac + local jars + JUnitCore text output (sandboxes without Maven Central;
                             jars from $JARS_DIR or /opt/gradle-*/lib, like tools/payments_offline.sh)
                LOANOPS_JAVA_RUNNER=maven|offline forces one; default: offline if the jars exist, else maven.

A row: {"suite", "classname", "name", "passed", "generated", "message"}.
"""

from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


class RunnerError(RuntimeError):
    pass


def parse_junit_xml(path: Path, suite: str, generated_marker: str) -> list[dict]:
    out = []
    for tc in ET.parse(path).getroot().iter("testcase"):
        bad = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
        cls = tc.get("classname", "")
        out.append({
            "suite": suite, "classname": cls, "name": tc.get("name", ""),
            "passed": bad is None and tc.find("skipped") is None,
            "generated": generated_marker in cls,
            "message": (bad.get("message") or "")[:500] if bad is not None else "",
        })
    return out


def run_pytest(svc: Path, junit_xml: Path, log: Path) -> list[dict]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit_xml}"],
        cwd=svc, capture_output=True, text=True,
    )
    log.write_text(proc.stdout + proc.stderr)
    if not junit_xml.exists():
        raise RunnerError(f"pytest produced no report (exit {proc.returncode}):\n{proc.stdout}{proc.stderr}")
    return parse_junit_xml(junit_xml, "pytest", "tests.generated.")


def _jars_dir() -> str | None:
    d = os.environ.get("JARS_DIR") or next(iter(sorted(glob.glob("/opt/gradle-*/lib"))), None)
    return d if d and glob.glob(f"{d}/junit-[0-9]*.jar") else None


def java_runner() -> str:
    forced = os.environ.get("LOANOPS_JAVA_RUNNER")
    if forced in ("maven", "offline"):
        return forced
    return "offline" if _jars_dir() else "maven"


def run_junit(svc: Path, generated_class: str, log: Path, reports_dir: Path) -> list[dict]:
    return _junit_offline(svc, generated_class, log) if java_runner() == "offline" else \
        _junit_maven(svc, generated_class, log, reports_dir)


def _junit_maven(svc: Path, generated_class: str, log: Path, reports_dir: Path) -> list[dict]:
    proc = subprocess.run(["mvn", "-q", "-B", "test", "-Dmaven.test.failure.ignore=true"],
                          cwd=svc, capture_output=True, text=True)
    log.write_text(proc.stdout + proc.stderr)
    xmls = sorted((svc / "target/surefire-reports").glob("TEST-*.xml"))
    if not xmls:
        raise RunnerError(f"maven produced no surefire reports (exit {proc.returncode}):\n{proc.stdout[-3000:]}{proc.stderr[-3000:]}")
    reports_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for x in xmls:
        (reports_dir / x.name).write_bytes(x.read_bytes())
        rows += parse_junit_xml(x, "junit", generated_class)
    return rows


def _junit_offline(svc: Path, generated_class: str, log: Path) -> list[dict]:
    jars = _jars_dir()
    if not jars:
        raise RunnerError("offline JUnit runner needs JARS_DIR (jackson, junit, hamcrest jars)")

    def jar(name: str) -> str:
        found = sorted(glob.glob(f"{jars}/{name}-[0-9]*.jar"))
        if not found:
            raise RunnerError(f"{name} jar not found in {jars}")
        return found[0]

    runtime = ":".join(jar(n) for n in ("jackson-databind", "jackson-core", "jackson-annotations", "jackson-datatype-jsr310"))
    test_cp = f"{runtime}:{jar('junit')}:{jar('hamcrest-core')}"
    out = svc / "target/offline"
    (out / "main").mkdir(parents=True, exist_ok=True)
    (out / "test").mkdir(parents=True, exist_ok=True)
    main_src = [str(p) for p in (svc / "src/main/java").rglob("*.java")]
    test_src = [str(p) for p in (svc / "src/test/java").rglob("*.java")]
    logs = []
    for cmd in (["javac", "--release", "17", "-d", str(out / "main"), "-cp", runtime, *main_src],
                ["javac", "--release", "17", "-d", str(out / "test"), "-cp", f"{out / 'main'}:{test_cp}", *test_src]):
        p = subprocess.run(cmd, capture_output=True, text=True)
        logs.append(p.stdout + p.stderr)
        if p.returncode != 0:
            log.write_text("\n".join(logs))
            raise RunnerError(f"javac failed:\n{p.stdout}{p.stderr}")

    classes = {}  # fqcn -> [test method names], read from source (JUnitCore prints failures only)
    for f in (svc / "src/test/java").rglob("*Test.java"):
        src = f.read_text()
        pkg = re.search(r"^package\s+([\w.]+);", src, re.M)
        fq = f"{pkg.group(1)}.{f.stem}" if pkg else f.stem
        classes[fq] = re.findall(r"@Test\b[^{;]*?public\s+void\s+(\w+)\s*\(", src, re.S)
    p = subprocess.run(["java", "-cp", f"{out / 'main'}:{out / 'test'}:{test_cp}", "org.junit.runner.JUnitCore",
                        *sorted(classes)], capture_output=True, text=True)
    logs.append(p.stdout + p.stderr)
    log.write_text("\n".join(logs))
    if "Tests run:" not in p.stdout and not re.search(r"^OK \(", p.stdout, re.M):
        raise RunnerError(f"JUnitCore did not run (exit {p.returncode}):\n{p.stdout[-3000:]}{p.stderr[-3000:]}")
    failed = {}
    for m in re.finditer(r"(?m)^\d+\) (\w+)\(([\w.$]+)\)\n(.*)$", p.stdout):
        failed[(m.group(2), m.group(1))] = m.group(3)[:500]
    return [{"suite": "junit", "classname": fq, "name": name, "passed": (fq, name) not in failed,
             "generated": generated_class in fq, "message": failed.get((fq, name), "")}
            for fq, names in classes.items() for name in names]
