#!/usr/bin/env python3
"""The QA gate's runner (specs/projects/factory/phase_plans/qa_gate.md). A local QA the owner runs; never CI.

    python3 tests/qa.py list
    python3 tests/qa.py run --fake                     # unit rows only; no hc, login or network
    python3 tests/qa.py run --rehearse                 # each replay scenario with fake agents: checks the driver only
    python3 tests/qa.py run --real --candidate DIR [--only QA-001,...] [--evidence DIR]   # a person, outside a sandbox
    python3 tests/qa.py judge DIR [--out FILE]         # judge a saved run again from what it saved, with no agents
    python3 tests/qa.py compare OLD NEW                # result files, or: compare --sha OLD NEW --mode fake|real

Verdicts come from saved records only: pass (the assertion held, with the records it read), fail (the records
contradict it) or not_run (a precondition never held or the proof is missing; never a pass). An observed row is
reported and compared and never counts toward the gate. Each attempt writes its own result file,
tests/qa-results/<candidate sha>-<fake|real>-<run id>.json, and a run's evidence stays outside the repository.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
CHECKLIST = TESTS / "qa.toml"
RESULTS = TESTS / "qa-results"
VERDICTS = ("pass", "fail", "not_run")
BY = {"unit": ("test",), "live": ("case", "subcase", "role", "harnesses"), "e2e": ("tracker", "operator"),
      "replay": ("scenario", "assert"), "unexercised": ("why",)}
ID = re.compile(r"QA-\d{3}")
BOUND = 300


def bounded(text):
    text = str(text)
    return text if len(text) <= BOUND else text[:BOUND - 3] + "..."


def sha256(path):
    try:
        return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def module(name, path):
    """A module from a file, imported once, without writing bytecode into the checkout."""
    if name in sys.modules:
        return sys.modules[name]
    sys.dont_write_bytecode = True
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


# ---------------------------------------------------------------- the checklist

def load(path=CHECKLIST):
    with open(path, "rb") as stream:
        return tomllib.load(stream).get("check", [])


def unit_tests(path=TESTS / "test_factory.py"):
    """Class.test names defined in the unit suite, read without importing it."""
    names, current = set(), None
    for line in pathlib.Path(path).read_text().splitlines():
        if match := re.match(r"class (\w+)\(", line):
            current = match[1]
        elif (match := re.match(r"    def (test_\w+)\(", line)) and current:
            names.add(f"{current}.{match[1]}")
    return names


def problems(checks, *, tests, cases, assertions, live=None):
    """Why the checklist is not well formed: [] when it is.
    cases: {case: {subcase, ...}} (live.CASES); assertions: {scenario: {assertion, ...}} (replay);
    live: the live module, whose REJUDGE and BETWEEN_TURNS predicates count as validators."""
    found, seen = [], set()
    for n, check in enumerate(checks, 1):
        ident = check.get("id")
        where = f"row {n} ({ident})"
        if not (isinstance(ident, str) and ID.fullmatch(ident)):
            found.append(f"{where}: id must look like QA-001")
        elif ident in seen:
            found.append(f"{where}: id is used twice")
        seen.add(ident)
        for key in ("rule", "source"):
            if not (isinstance(check.get(key), str) and check[key].strip()):
                found.append(f"{where}: {key} is missing")
        by = check.get("by")
        if by not in BY:
            found.append(f"{where}: by must be one of {', '.join(BY)}")
            continue
        missing = [key for key in BY[by] if key not in check]
        if missing:
            found.append(f"{where}: a {by} row needs {', '.join(missing)}")
            continue
        if by == "unit" and check["test"] not in tests:
            found.append(f"{where}: no test {check['test']}")
        elif by == "live" and check["subcase"] not in cases.get(check["case"], ()):
            found.append(f"{where}: live case {check['case']} has no subcase {check['subcase']}")
        elif by == "live" and not (check["harnesses"] and all(isinstance(h, str) for h in check["harnesses"])):
            found.append(f"{where}: harnesses must name at least one harness")
        elif by == "live" and live_validator(check, live) is None:
            found.append(f"{where}: no saved-proof validator for {' '.join(map(str, live_key(check)))}")
        elif by == "replay" and check["assert"] not in assertions.get(check["scenario"], ()):
            found.append(f"{where}: replay scenario {check['scenario']} has no assertion {check['assert']}")
        elif by == "e2e" and check["tracker"] != "file":
            found.append(f"{where}: only the file tracker is run (the GitHub login is not approved)")
        elif by == "unexercised" and not str(check["why"]).strip():
            found.append(f"{where}: an unexercised row needs a reason")
        if "observed" in check and not isinstance(check["observed"], bool):
            found.append(f"{where}: observed must be true or false")
    return found


def known_cases():
    live = module("live", TESTS / "live.py")
    return {case: {name for name, _, _ in subs} for case, subs in live.CASES.items()}


def known_assertions():
    replay = module("replay", TESTS / "replay.py")
    return {name: set(scenario.assertions) for name, scenario in replay.SCENARIOS.items()}


def validate(checks):
    found = problems(checks, tests=unit_tests(), cases=known_cases(), assertions=known_assertions(),
                     live=module("live", TESTS / "live.py"))
    if found:
        raise SystemExit("tests/qa.toml is not well formed:\n  " + "\n  ".join(found))


# ---------------------------------------------------------------- verdicts

def verdict(check, status, reason=None, refs=(), evidence=None):
    if status not in VERDICTS:
        raise ValueError(f"unknown verdict {status}")
    if status != "pass" and not reason:
        raise ValueError(f"a {status} verdict needs a reason")
    row = {"id": check["id"], "by": check["by"], "verdict": status, "observed": bool(check.get("observed"))}
    if reason:
        row["reason"] = bounded(reason)
    if refs:
        row["refs"] = list(refs)
    if evidence:
        row["evidence"] = str(evidence)
    return row


def fold(statuses):
    """Several harnesses for one row: any fail is a fail, else any not_run is not_run, else pass."""
    statuses = list(statuses)
    if not statuses:
        return "not_run"
    return "fail" if "fail" in statuses else "not_run" if "not_run" in statuses else "pass"


def judge_unit(check, results):
    """results: the saved unit.json, {Class.test: {"status": pass|fail|error|skipped, "detail": ...}}."""
    saved = (results or {}).get(check["test"])
    if not isinstance(saved, dict) or saved.get("status") not in ("pass", "fail", "error", "skipped"):
        return verdict(check, "not_run", "no saved result for this test")
    if saved["status"] == "pass":
        return verdict(check, "pass", refs=[check["test"]])
    if saved["status"] == "skipped":
        return verdict(check, "not_run", f"skipped: {saved.get('detail') or 'no reason'}")
    return verdict(check, "fail", f"{saved['status']}: {saved.get('detail') or 'no detail'}", refs=[check["test"]])


# A saved live verdict is kept only when its proof holds the fields its row needs and they agree with its status.
# A saved pass needs every recorded condition the driver's own pass rule checked; a saved fail needs the proof present
# (a failure the saved fields cannot show stays a failure: it never becomes a pass). Otherwise: not_run.

def _delivered(outcome):
    return isinstance(outcome, (list, tuple)) and outcome[:1] == ["delivered"] or (
        isinstance(outcome, dict) and outcome.get("o") == "delivered")


def _replace_waiting(p):
    out = p.get("outcomes") or {}
    return (p.get("queued_before_replace") is True and p.get("say_line") is True and isinstance(p.get("new"), int)
            and list(out.get("old") or ()) == ["dropped", f"replaced by message {p['new']}"]
            and _delivered(list(out.get("new") or ())) and len(p.get("receipt") or ()) == 1)


def _drop_one(p):
    ids, out = p.get("ids") or [], [list(o or ()) for o in p.get("outcomes") or []]
    return (len(ids) == 3 and len(out) == 3 and p.get("queued_before_drop") is True and p.get("drop_exit") == 0
            and str(p.get("drop_output", "")).strip() == f"message {ids[1]} for @lead-dev: dropped"
            and out[1][:1] == ["dropped"] and str((out[1] + [""])[1]).startswith("dropped by @")
            and out[0][:1] == out[2][:1] == ["delivered"] and len(p.get("acted") or ()) == 2)


def _cancel_report(p):
    return (bool(p.get("reports")) and p.get("queued_held") is True and p.get("held_until_release") is True
            and p.get("release_exit") == 0 and p.get("held_action_count") == 1
            and p.get("task_finished_after_notice") is False and _delivered(list(p.get("notice_outcome") or ())))


def _seen_once(seen):
    return isinstance(seen, dict) and (seen.get("source") != "submitted input" or seen.get("count") == 1)


def _envelope(p):
    out = p.get("outcomes") or {}
    return (len(out) == 2 and all(_delivered(list(o or ())) for o in out.values()) and p.get("same_inbox") is True
            and len(p.get("reply_ids") or ()) == 1 and _seen_once(p.get("ordinary_seen"))
            and _seen_once(p.get("note_seen")))


def _batch(p):
    deliveries = p.get("deliveries") or []
    turns = {d.get("turn") for d in deliveries if isinstance(d, dict)}
    return (bool(deliveries) and all(isinstance(d, dict) and d.get("o") == "delivered"
                                     and d.get("term") == p.get("terminal") for d in deliveries)
            and p.get("working_at_release") is True
            and all(list(o or ())[:1] == ["queued"] for o in p.get("outcomes_before_release") or [None])
            and p.get("markers_before_release") == [] and len(turns) == 1
            and type(next(iter(turns))) is int and type(p.get("start_turn")) is int
            and next(iter(turns)) > p["start_turn"] and p.get("inputs_with_all_headers") == [True]
            and len(p.get("action_order") or ()) >= 2)


def _linked_answer(p):
    deliveries = p.get("deliveries") or {}
    return (len(p.get("answers") or ()) == 1 and len(deliveries) == 2 and all(_delivered(d) for d in deliveries.values())
            and bool(p.get("seen")) and _seen_once(p.get("seen")))


def _quiet_names_missing(p):
    return (isinstance(p.get("note"), int) and p.get("quiet_delivered") is True
            and p.get("quiet_only_missing_reviewer") is True)


def _waiver_survives_restart(p):
    return p.get("waive_exit") == 0 and bool(p.get("keeper_restart")) and p.get("closed_after_restart") is True


def _deferred_update(p):
    deliveries = p.get("deliveries") or []
    turns = {d.get("turn") for d in deliveries if isinstance(d, dict)}
    before, after = p.get("before_turn"), p.get("after_turn")
    return (bool(p.get("keeper_restart")) and p.get("absent") is True and p.get("inbox_proved") is True
            and bool(p.get("queued")) and all(list(o or ())[:1] == ["queued"] for o in p["queued"].values())
            and len(deliveries) == len(p.get("updates") or ()) + 1 >= 2
            and all(isinstance(d, dict) and d.get("o") == "delivered" and d.get("started") is True for d in deliveries)
            and type(before) is int and type(after) is int and after > before and len(turns) == 1
            and type(next(iter(turns))) is int and next(iter(turns)) >= before and p.get("full_envelopes") is True
            and len({d.get("term") for d in deliveries}) == 1)


def _deferred_overflow(p):
    update, receipt = p.get("update"), p.get("waking_receipt") or {}
    return (type(update) is int and p.get("quiet_counted") is True and (p.get("before") or {}).get("o") == "queued"
            and (p.get("after") or {}).get("o") == "delivered" and receipt.get("o") == "delivered"
            and receipt.get("missed") == [update] and p.get("separate_inputs") is True)


# (case, subcase) or (case, subcase, fact) -> a predicate over the saved proof that checks values and how they
# relate. live.PROOF_NEEDED only names fields, so it is never one; live.REJUDGE and live.BETWEEN_TURNS are reused
# where they have the subcase. A fact row (case 15) judges one named fact of a proof that holds several.
LIVE_VALIDATORS = {(11, "replace-waiting"): _replace_waiting, (11, "drop-one"): _drop_one,
                   (12, "cancel-report"): _cancel_report, (13, "envelope"): _envelope, (14, "batch"): _batch,
                   (15, "linked-replies", "linked-answer"): _linked_answer,
                   (15, "linked-replies", "quiet-names-missing"): _quiet_names_missing,
                   (15, "linked-replies", "waiver-survives-restart"): _waiver_survives_restart,
                   (16, "deferred-update"): _deferred_update, (16, "deferred-overflow"): _deferred_overflow}


def live_key(check):
    return (check["case"], check["subcase"], check["fact"]) if "fact" in check else (check["case"], check["subcase"])


def live_validator(check, live=None):
    """The predicate for a live row, or None."""
    key = live_key(check)
    if key in LIVE_VALIDATORS:
        return LIVE_VALIDATORS[key]
    if live is not None and "fact" not in check:
        return getattr(live, "REJUDGE", {}).get(key) or getattr(live, "BETWEEN_TURNS", {}).get(key)
    return None


def judge_live_row(check, saved, live=None):
    """One harness's saved row from live.py qualify --json, judged again: (status, reason).
    A saved pass is kept only when the predicate holds on its proof; a saved fail needs its proof present (a failure
    the saved fields cannot show stays a failure, never a pass). A fact row is judged from its fact alone."""
    if not isinstance(saved, dict):
        return "not_run", "no saved row"
    status = saved.get("status")
    if status == "not_run":
        return "not_run", saved.get("reason") or "not run"
    if status not in ("pass", "fail"):
        return "not_run", f"saved status {status!r}"
    proof = saved.get("proof")
    if not isinstance(proof, dict) or not proof:
        return "not_run", "no saved proof"
    holds = bool(live_validator(check, live)(proof))
    if "fact" in check:
        return ("pass", None) if holds else ("fail", f"the saved proof contradicts {check['fact']}")
    if status == "pass" and not holds:
        return "not_run", "the saved proof does not hold every condition of a pass"
    return status, saved.get("reason") if status == "fail" else None


def judge_live(check, folder):
    statuses, reasons, refs = [], [], []
    for harness in check["harnesses"]:
        path = pathlib.Path(folder) / "live" / f"{check['role']}-{harness}.json"
        try:
            rows = json.loads(path.read_text()).get("rows") or []
        except (OSError, ValueError):
            rows = []
        saved = next((r for r in rows if (r.get("case"), r.get("subcase"), r.get("role"), r.get("harness"))
                      == (check["case"], check["subcase"], check["role"], harness)), None)
        status, reason = judge_live_row(check, saved, module("live", TESTS / "live.py"))
        statuses.append(status)
        if reason:
            reasons.append(f"{harness}: {reason}")
        refs.append(f"{path.name}: case {check['case']} {check['subcase']} {harness}")
    status = fold(statuses)
    reason = None if status == "pass" else "; ".join(reasons) or f"{status} with no saved reason"
    return verdict(check, status, reason, refs=refs, evidence=pathlib.Path(folder) / "live")


def judge_e2e(check, folder, expected_sha=None):
    """The e2e row from the driver's saved result and its private Evidence snapshot (e2e.py --evidence-json): kept
    only when e2e.judge on the snapshot gives the saved rows again."""
    folder = pathlib.Path(folder) / "e2e"
    e2e = module("e2e", TESTS / "e2e.py")
    try:
        saved = json.loads((folder / "result.json").read_text())
        raw = (folder / "evidence.json").read_bytes()
        snapshot = json.loads(raw)
    except (OSError, ValueError):
        return verdict(check, "not_run", "no saved e2e result and evidence snapshot", evidence=folder)
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha is not None and digest != expected_sha:
        return verdict(check, "not_run", "the evidence snapshot is not the one this run recorded", evidence=folder)
    try:
        rows = e2e.judge(e2e.evidence_from(snapshot))
    except (KeyError, TypeError, ValueError) as error:
        return verdict(check, "not_run", f"the evidence snapshot cannot be read: {bounded(error)}", evidence=folder)
    if rows != saved.get("rows"):
        return verdict(check, "not_run", "the saved rows differ from a judge of the saved evidence", evidence=folder)
    failed = [r for r in rows if r["status"] not in ("pass", "measured")]
    refs = [f"evidence.json sha256 {digest}",
            *(f"{r['name']}{' ' + r['item'] if r.get('item') else ''}: {r['status']}" for r in rows)]
    # The run's overall status can fail outside its rows (an installed Factory seen, a sampler error): it is never
    # promoted, and one that disagrees with the rows is not evidence of either.
    overall, detail = saved.get("status"), saved.get("detail")
    if overall not in ("pass", "fail", "not_run"):
        return verdict(check, "not_run", f"no saved overall status ({overall!r})", refs=refs, evidence=folder)
    if overall != "pass":
        return verdict(check, overall, f"the run's status is {overall}: {detail or 'no detail saved'}", refs=refs,
                       evidence=folder)
    if not failed:
        return verdict(check, "pass", refs=refs, evidence=folder)
    return verdict(check, "not_run", "the run's status is pass but its rows are not: "
                   + "; ".join(f"{r['name']}: {r['status']}" for r in failed), refs=refs, evidence=folder)


def judge_replay(check, folder):
    replay = module("replay", TESTS / "replay.py")
    scenario = replay.SCENARIOS[check["scenario"]]
    path = pathlib.Path(folder) / "replay" / check["scenario"]
    if not (path / "manifest.json").exists():
        return verdict(check, "not_run", "the scenario was not run", evidence=path)
    status, reason, refs = scenario.assertions[check["assert"]](path)
    return verdict(check, status, reason, refs=refs, evidence=path)


def judge_check(check, folder, unit_results, recorded=None):
    by = check["by"]
    if by == "unit":
        return judge_unit(check, unit_results)
    if by == "live":
        return judge_live(check, folder)
    if by == "e2e":
        return judge_e2e(check, folder, (recorded or {}).get("e2e_evidence_sha256"))
    if by == "replay":
        return judge_replay(check, folder)
    return verdict(check, "not_run", f"unexercised: {check['why']}")


def judge_folder(folder, checks, mode):
    """Every selected row from what the run saved in folder, and nothing else."""
    folder = pathlib.Path(folder)
    try:
        unit_results = json.loads((folder / "unit.json").read_text())
    except (OSError, ValueError):
        unit_results = None
    try:
        recorded = json.loads((folder / "recorded.json").read_text())
    except (OSError, ValueError):
        recorded = {}
    rows = []
    for check in checks:
        if mode == "fake" and check["by"] not in ("unit", "unexercised"):
            rows.append(verdict(check, "not_run", "real mode only"))
        elif check["by"] == "e2e" and "e2e_evidence_sha256" not in recorded:
            rows.append(verdict(check, "not_run", "the run recorded no e2e evidence snapshot", evidence=folder / "e2e"))
        else:
            rows.append(judge_check(check, folder, unit_results, recorded))
    return rows


# ---------------------------------------------------------------- running

def run_unit_tests(names, candidate):
    """{Class.test: {"status", "detail"}} from one subprocess of the candidate's own suite."""
    if not names:
        return {}
    done = subprocess.run([sys.executable, "-B", str(pathlib.Path(__file__).resolve()), "_unit",
                           "--suite", str(candidate / "tests"), *sorted(names)],
                          cwd=candidate, capture_output=True, text=True, timeout=3600, check=False)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {name: {"status": "error", "detail": bounded(done.stderr[-BOUND:] or "the suite did not run")}
                for name in names}


def _unit_main(suite, names):
    """Run named tests of tests/test_factory.py in this process and print one JSON line."""
    import unittest
    sys.path.insert(0, suite)
    sys.dont_write_bytecode = True
    import test_factory
    results = {}

    class Collect(unittest.TestResult):
        def addSuccess(self, test):
            results[test.id().split(".", 1)[1]] = {"status": "pass"}

        def addFailure(self, test, err):
            results[test.id().split(".", 1)[1]] = {"status": "fail", "detail": bounded(err[1])}

        def addError(self, test, err):
            results[test.id().split(".", 1)[1]] = {"status": "error", "detail": bounded(err[1])}

        def addSkip(self, test, reason):
            results[test.id().split(".", 1)[1]] = {"status": "skipped", "detail": bounded(reason)}

    loader = unittest.TestLoader()
    for name in names:
        try:
            suite_ = loader.loadTestsFromName(name, test_factory)
        except (AttributeError, ImportError) as error:
            results[name] = {"status": "error", "detail": bounded(error)}
            continue
        with open(os.devnull, "w") as quiet:
            stdout, stderr = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = quiet
            try:
                suite_.run(Collect())
            finally:
                sys.stdout, sys.stderr = stdout, stderr
    print(json.dumps(results))


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=False).stdout.strip()


def candidate_problems(candidate, sha=None):
    """The rules of a real run for the candidate checkout: [] when they hold."""
    found = []
    head = git(candidate, "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        return [f"{candidate} is not a git checkout"]
    if sha and not head.startswith(sha):
        found.append(f"the candidate is at {head}, not {sha}")
    if subprocess.run(["git", "-C", str(candidate), "symbolic-ref", "-q", "HEAD"], capture_output=True,
                      check=False).returncode == 0:
        found.append("the candidate must be a detached checkout")
    if git(candidate, "status", "--porcelain=v1", "--untracked-files=all"):
        found.append("the candidate has changes or untracked files")
    return found


def run_id():
    """Unique per attempt and sortable by start: UTC second, then nanoseconds within it, then the process."""
    now = time.time_ns()
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now / 1e9)) + f"-{now % 10**9:09d}-{os.getpid()}"


def result_path(sha, mode, ident, results=RESULTS):
    return pathlib.Path(results) / f"{sha}-{mode}-{ident}.json"


def write_result(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(data, indent=1) + "\n")
    os.replace(temporary, path)


def factory_version(candidate):
    try:
        return module("qa_candidate_factory", candidate / "skill/scripts/factory.py").VERSION
    except Exception as error:                 # noqa: BLE001 -- recorded, never fatal for the record
        return f"unreadable: {bounded(error)}"


def start_result(mode, candidate, checks, ident, evidence, results=RESULTS):
    sha = git(candidate, "rev-parse", "HEAD")
    data = {"run_id": ident, "mode": mode, "candidate": sha, "candidate_dirty": bool(git(candidate, "status", "--porcelain")),
            "factory_version": factory_version(candidate), "complete": False,
            "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "finished": None,
            "hashes": {name: sha256(candidate / "tests" / name) for name in ("qa.toml", "qa.py", "replay.py",
                                                                              "live.py", "e2e.py")},
            "harnesses": {}, "evidence": str(evidence), "rows": []}
    path = result_path(sha, mode, ident, results)
    write_result(path, data)
    return path, data


def finish_result(path, data, rows, harnesses=None):
    data.update(rows=rows, complete=True, finished=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    if harnesses:
        data["harnesses"] = harnesses
    write_result(path, data)


def default_evidence(ident):
    base = pathlib.Path(os.environ.get("XDG_STATE_HOME") or pathlib.Path.home() / ".local/state")
    return base / "factory-qa" / ident


def private_folder(path):
    path = pathlib.Path(path).resolve()
    if str(path).startswith("/tmp/") or path == pathlib.Path("/tmp") or str(path).startswith(str(ROOT) + "/"):
        raise SystemExit(f"evidence must stay outside /tmp and the repository, not {path}")
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def run(args, checks):
    candidate = pathlib.Path(args.candidate).resolve()
    if args.only:
        wanted = set(args.only.split(","))
        unknown = wanted - {c["id"] for c in checks}
        if unknown:
            raise SystemExit(f"no such rows: {', '.join(sorted(unknown))}")
        checks = [c for c in checks if c["id"] in wanted]
    mode = "real" if args.real else "fake"
    if args.real:
        found = candidate_problems(candidate, args.sha)
        if found:
            raise SystemExit("refused: " + "; ".join(found))
    ident = run_id()
    evidence = private_folder(args.evidence or default_evidence(ident))
    path, data = start_result(mode, candidate, checks, ident, evidence, pathlib.Path(args.results))
    units = {c["test"] for c in checks if c["by"] == "unit"}
    write_result(evidence / "unit.json", run_unit_tests(units, candidate))
    harnesses = {}
    if args.real:
        harnesses = run_real_drivers(candidate, checks, evidence)
    rows = judge_folder(evidence, checks, mode)
    finish_result(path, data, rows, harnesses)
    write_result(evidence / "run.json", {"run_id": ident, "mode": mode, "candidate": data["candidate"],
                                         "checks": [c["id"] for c in checks], "result": str(path)})
    print_rows(rows)
    print(f"result: {path}")
    return 0


def run_real_drivers(candidate, checks, evidence):
    """Each live profile, the e2e run and each replay scenario the selected rows need, once."""
    versions = {}
    profiles = {}
    for check in checks:
        if check["by"] == "live":
            for harness in check["harnesses"]:
                profiles.setdefault((check["role"], harness), set()).add(check["case"])
    (evidence / "live").mkdir(exist_ok=True)
    for (role, harness), cases in sorted(profiles.items()):
        out = evidence / "live" / f"{role}-{harness}.json"
        command = [sys.executable, "-B", str(candidate / "tests/live.py"), "qualify", harness, "--role", role,
                   "--json", str(out)]
        for case in sorted(cases):
            command += ["--case", str(case)]
        subprocess.run(command, cwd=candidate, check=False)
        try:
            versions.update(json.loads(out.read_text()).get("versions") or {})
        except (OSError, ValueError):
            pass
    for check in checks:
        if check["by"] == "e2e":
            folder = evidence / "e2e"
            folder.mkdir(exist_ok=True)
            subprocess.run([sys.executable, "-B", str(candidate / "tests/live.py"), "e2e", "--tracker", "file",
                            "--operator", check["operator"], "--json", str(folder / "result.json"),
                            "--evidence-json", str(folder / "evidence.json")], cwd=candidate, check=False)
            digest = sha256(folder / "evidence.json")
            if digest:
                write_result(evidence / "recorded.json", {"e2e_evidence_sha256": digest})
            break
    for scenario in sorted({c["scenario"] for c in checks if c["by"] == "replay"}):
        subprocess.run([sys.executable, "-B", str(candidate / "tests/replay.py"), "run", scenario,
                        "--candidate", str(candidate), "--out", str(evidence / "replay" / scenario)],
                       cwd=candidate, check=False)
    return versions


def rehearse(args):
    """Each replay scenario with fake agents, to check the driver and its assertions still run. Decides no row."""
    replay = module("replay", TESTS / "replay.py")
    candidate = pathlib.Path(args.candidate).resolve()
    evidence = private_folder(args.evidence or default_evidence(run_id() + "-rehearsal"))
    failed = []
    for name, scenario in replay.SCENARIOS.items():
        out = evidence / name
        done = subprocess.run([sys.executable, "-B", str(candidate / "tests/replay.py"), "run", name, "--fixture",
                               "--candidate", str(candidate), "--out", str(out)], cwd=candidate, check=False)
        try:
            results = {key: fn(out)[0] for key, fn in scenario.assertions.items()}
        except Exception as error:             # noqa: BLE001 -- a rehearsal reports every broken assertion
            results = {"error": bounded(error)}
        ok = done.returncode == 0 and (out / "manifest.json").exists() and "error" not in results
        print(f"{'ok' if ok else 'FAILED'} {name}: driver exit {done.returncode}; assertions {results}")
        if not ok:
            failed.append(name)
    print(f"rehearsal {'failed: ' + ', '.join(failed) if failed else 'ok'} (evidence {evidence})")
    return 1 if failed else 0


def print_rows(rows):
    for row in rows:
        flag = " (observed)" if row["observed"] else ""
        print(f"{row['id']} {row['verdict']}{flag}" + (f": {row['reason']}" if row.get("reason") else ""))


# ---------------------------------------------------------------- compare

def attempts(sha, mode, results=RESULTS):
    """Result files of one candidate (a SHA or prefix) and mode, oldest first."""
    found = []
    for path in pathlib.Path(results).glob(f"{sha}*-{mode}-*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if data.get("candidate", "").startswith(sha) and data.get("mode") == mode:
            found.append((data.get("run_id") or "", path.name, path, data))
    return [(path, data) for _, _, path, data in sorted(found, key=lambda item: item[:2])]


def newest_complete(sha, mode, results=RESULTS):
    complete = [(path, data) for path, data in attempts(sha, mode, results) if data.get("complete")]
    if not complete:
        raise SystemExit(f"no complete {mode} attempt for {sha}")
    return complete[-1]


def changes(old, new):
    """[(id, old verdict, new verdict, observed)] for rows whose verdict changed, gate rows first."""
    before = {r["id"]: r for r in old.get("rows", [])}
    after = {r["id"]: r for r in new.get("rows", [])}
    found = []
    for ident in sorted(set(before) | set(after)):
        a, b = before.get(ident), after.get(ident)
        va, vb = (a or {}).get("verdict", "absent"), (b or {}).get("verdict", "absent")
        if va != vb:
            found.append((ident, va, vb, bool((b or a).get("observed"))))
    return sorted(found, key=lambda change: (change[3], change[0]))


def compare(old, new, out=print):
    """Print only the changed rows; 1 when a gate row left pass."""
    if old.get("mode") != new.get("mode"):
        raise SystemExit("compare needs two results of the same mode")
    found = changes(old, new)
    for ident, before, after, observed in found:
        out(f"{ident}{' (observed)' if observed else ''}: {before} -> {after}")
    if not found:
        out("no verdict changed")
    return 1 if any(not observed and before == "pass" for _, before, _, observed in found) else 0


# ---------------------------------------------------------------- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    mode = r.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fake", action="store_true")
    mode.add_argument("--rehearse", action="store_true")
    mode.add_argument("--real", action="store_true")
    r.add_argument("--candidate", default=str(ROOT), help="the checkout under test (a real run: clean and detached)")
    r.add_argument("--sha", help="a real run refuses a candidate at any other commit")
    r.add_argument("--only", help="comma-separated row IDs")
    r.add_argument("--evidence", help="a private folder outside /tmp and the repository")
    r.add_argument("--results", default=str(RESULTS))
    j = sub.add_parser("judge")
    j.add_argument("folder")
    j.add_argument("--out", help="also write the judged rows to this file")
    c = sub.add_parser("compare")
    c.add_argument("old")
    c.add_argument("new")
    c.add_argument("--sha", action="store_true", help="OLD and NEW are candidate SHAs: their newest complete attempts")
    c.add_argument("--mode", choices=("fake", "real"))
    c.add_argument("--results", default=str(RESULTS))
    u = sub.add_parser("_unit")
    u.add_argument("--suite", required=True)
    u.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    if args.command == "_unit":
        _unit_main(args.suite, args.names)
        return 0
    checks = load()
    if args.command == "list":
        for check in checks:
            flag = " (observed)" if check.get("observed") else ""
            print(f"{check['id']} {check['by']}{flag}: {check['rule']} [{check['source']}]")
        return 0
    validate(checks)
    if args.command == "run":
        return rehearse(args) if args.rehearse else run(args, checks)
    if args.command == "judge":
        saved = json.loads((pathlib.Path(args.folder) / "run.json").read_text())
        chosen = [c for c in checks if c["id"] in set(saved["checks"])]
        rows = judge_folder(args.folder, chosen, saved["mode"])
        print_rows(rows)
        if args.out:
            write_result(pathlib.Path(args.out), {"judged": str(args.folder), "mode": saved["mode"], "rows": rows})
        return 0
    if args.sha:
        if not args.mode:
            raise SystemExit("compare --sha needs --mode")
        old, new = newest_complete(args.old, args.mode, args.results)[1], newest_complete(args.new, args.mode,
                                                                                          args.results)[1]
    else:
        old, new = (json.loads(pathlib.Path(p).read_text()) for p in (args.old, args.new))
    return compare(old, new)


if __name__ == "__main__":
    sys.exit(main())
