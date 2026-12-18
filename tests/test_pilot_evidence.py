"""Synthetic gate tests. These fixtures have no operational authority."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest
from scripts.ask_eval.fixtures import expectation_digest
from scripts.pilot_evidence import (
    ISOLATION,
    Day,
    Freeze,
    Packet,
    Verdict,
    checked,
    review,
)
from scripts.warehouse_readiness import ASK, STOPS, ids
from tests.test_warehouse_readiness import DAY, complete, policy


def sample():
    data = {}

    def save(item):
        raw = json.dumps(item).encode()
        digest = hashlib.sha256(raw).hexdigest()
        data[digest] = raw
        return digest

    evidence = complete()
    proofs = evidence["proofs"]
    for key in proofs:
        proofs[key] = save({"reviewed": key})
    timing = {}
    starts = {}
    for key in ("ast_to", "three_point_attempt_rate"):
        author = "engineer-" + key
        starts[key] = save(
            dict(
                key=key,
                author=author,
                started=1,
                base=save("base"),
                catalog=save("catalog"),
            )
        )
        body = dict(patch=save("diff-" + key), trial=save(key))
        attempts = save(dict(**body, passed=True, seconds=14400))
        timing[key] = save(
            dict(
                **body,
                key=key,
                start=starts[key],
                attempts=attempts,
                author=author,
                minutes=240,
            )
        )
    proofs["supported_metric_parity"] = save(timing)
    manifests = [save("one"), save("two")]
    starts.update(
        manifests=tuple(manifests),
        ledger=save("boxes"),
        adapter=save(
            dict(author="mapper", manifest=manifests[1], started="2026-06-01T00:00:00Z")
        ),
    )
    feeds = []
    for manifest, mapping in zip(
        manifests, ("remaining-ms/1", "elapsed-ms/1"), strict=True
    ):
        feed = dict(
            manifest=manifest, stage=save(mapping), candidate=save(["season", manifest])
        )
        receipt = save(
            dict(
                **feed,
                mapping_version=mapping,
                holds=[],
                accepted=1230,
                ledger=starts["ledger"],
            )
        )
        feeds.append(
            dict(
                **feed, mapping=mapping, provider="provider-" + mapping, receipt=receipt
            )
        )
    pair = save(
        dict(
            schema="shot_pair/1",
            games=1230,
            release_id=evidence["release"],
            ledger=starts["ledger"],
            status="inactive",
            expires_at="2026-08-01T00:00:00Z",
            inputs=feeds,
        )
    )
    proofs["authorized_event_season"] = pair
    proofs["adapter_replay"] = save(
        dict(
            start=starts["adapter"],
            finished="2026-06-01T17:00:00Z",
            external_waits=[
                dict(
                    start="2026-06-01T01:00:00Z",
                    end="2026-06-01T02:00:00Z",
                    evidence=save("external"),
                )
            ],
            patch=save("map"),
            tests=save("trace"),
            pair=pair,
        )
    )
    window = save(
        dict(
            status="ready_for_review",
            deadlines=evidence["deadlines"],
            holds=[],
            missing_watch=[],
            detection_minutes=30,
            recovery_minutes=60,
            receipts={
                d: dict(publication_id=d, generation=1, sha256=save(["review", d]))
                for d in evidence["deadlines"]
            },
        )
    )
    items = []
    results = []
    for label in sorted(ids(ASK)):
        family = label.split("-")[0]
        abstain = family == "abstain"
        key = label.replace("-", "_")
        payload = dict(
            claim_validation=dict(error_count=0),
            status="unsupported" if abstain else "ok",
            tables=[] if abstain else [label],
        )
        checks = [dict(path="status", equals=payload["status"])]
        checks.append(
            dict(path="tables", equals=[])
            if abstain
            else dict(path="tables.0", equals=label)
        )
        question = "Fixture " + key
        turns = [dict(question=question, checks=checks)] * (
            2 if family == "follow_up" else 1
        )
        case = dict(id=key, family=family, turns=turns)
        case["review"] = dict(
            status="approved",
            reviewer="operator",
            reviewed_at="2026-06-01T00:00:00Z",
            expectation_sha256=expectation_digest(case),
        )
        items.append(case)
        observations = [
            dict(http_status=200, passed=True, question=question, payload=payload)
        ] * len(turns)
        results.append(
            dict(id=key, parity=True, modes=dict(json=observations, sse=observations))
        )
    matrix = save(dict(schema_version=2, human_reviewed=True, cases=items))
    p = policy()
    p.enabled_planners = {"local": "reference", "example": "model"}
    freeze = Freeze(
        policy=p,
        matrix=matrix,
        starts=starts,
        grader=hashlib.sha256(
            Path("scripts/ask_eval/grading.py").read_bytes()
        ).hexdigest(),
        evaluator=save("evaluator"),
        development=save(dict(cases=[])),
        providers={"example": "openai"},
        call_caps={"example": 300},
        budget=proofs["budget_review"],
        source=save("source"),
        code="2" * 64,
        author="builder",
        reviewer="operator",
    )
    freeze_pin = save(freeze.model_dump())
    proofs["workspace_isolation"] = save(
        dict(
            freeze=freeze_pin,
            owners=[save("a"), save("b")],
            workers=[save("w1"), save("w2")],
            checks={name: save(["trace", name]) for name in ISOLATION},
        )
    )
    runs = []
    for n in range(4):
        run_id = f"run{n}"
        report = dict(
            code_sha256=freeze.code,
            grader_sha256=freeze.grader,
            evaluator_sha256=freeze.evaluator,
            execution_id="execution-" + run_id,
            pilot_freeze=freeze_pin,
            request_count=220,
            provider="openai" if n else "reference",
            case_sha256=matrix,
            source_sha256=freeze.source,
            cases=items,
            results=results,
            label=run_id,
            harness_passed=True,
            model="example" if n else "reference",
            execution_mode="live_planner_synthetic_http"
            if n
            else "reference_frozen_source_http",
            runtime=dict(
                planner="example" if n else "reference",
                model_calls=int(n > 0),
                model_usage=[dict(call=1, model="example", provider="openai")]
                if n
                else [],
                live=n > 0,
            ),
        )
        runs.append(
            Verdict(
                report=save(report),
                planner="example" if n else "local",
                run_id=run_id,
                display=dict.fromkeys(ids(ASK), True),
                unsupported_claims=0,
            )
        )

    def activity(n):
        actions = [save([n, i]) for i in range(2)]
        day = (DAY - timedelta(days=n)).isoformat()
        owner = save("participant")
        return save(
            dict(
                freeze=freeze_pin,
                day=day,
                stage="operator" if n == 8 else "opt_in",
                publication_id=day,
                participants={owner: True},
                approvals=dict.fromkeys(actions, owner),
                completed=actions,
                incidents=dict.fromkeys(STOPS, 0),
                cleanup_verified=True,
                ask_verified=True,
            )
        )

    days = [
        Day(
            day=DAY - timedelta(days=n),
            stage="operator" if n == 8 else "opt_in",
            participants=1,
            approved=2,
            completed=2,
            incidents=dict.fromkeys(STOPS, 0),
            receipt=activity(n),
        )
        for n in range(8, 0, -1)
    ]
    packet = Packet(
        freeze=save(freeze.model_dump()),
        evidence=save(evidence),
        operations=window,
        reviewer="operator",
        runs=runs,
        days=days,
    )
    return freeze, packet, data


def test_thresholds_each_model_and_reference():
    freeze, packet, data = sample()

    def check():
        return review(freeze, packet, lambda key: checked(data[key], key), DAY)

    assert check()["status"] == "ready_for_review"
    for i in range(1, 6):
        packet.runs[2].display[f"summary-{i:02}"] = False
    assert check()["score"] == 90
    packet.runs[2].display["summary-06"] = False
    assert "ask/example/2" in check()["blockers"]
    packet.runs[0].display["abstain-12"] = False
    assert "ask/local/1" in check()["blockers"]
    packet.runs.pop()
    assert "runs/example" in check()["blockers"]


@pytest.mark.parametrize(
    "defect",
    [
        "self",
        "incident",
        "missing",
        "stale",
        "claim",
        "duplicate",
        "digest",
        "parity",
        "controlled",
        "changed",
        "unreviewed",
    ],
)
def test_hold(defect):
    freeze, packet, data = sample()
    if defect == "self":
        freeze.author = " OPERATOR ".strip()
    if defect == "missing":
        del packet.days[-1].incidents["scope_substitution"]
    if defect == "incident":
        packet.days[2].incidents["cross_owner_access"] = 1
    if defect == "stale":
        packet.days[-1].day = DAY
    if defect == "claim":
        packet.runs[-1].unsupported_claims = 1
    if defect == "duplicate":
        packet.runs[-1] = packet.runs[2]
    if defect == "digest":
        data[packet.evidence] += b" "
    if defect == "unreviewed":
        data[freeze.matrix] = b'{"schema_version":2,"human_reviewed":false}'
    if defect in ("parity", "controlled", "changed"):
        pin = packet.runs[0].report
        report = json.loads(data[pin])
        if defect == "controlled":
            report["execution_mode"] = "controlled_planner_frozen_source_http"
        if defect == "changed":
            report["code_sha256"] = "a" * 64
        if defect == "parity":
            report["results"][0]["modes"]["sse"][0]["payload"]["status"] = "ok"
        data[pin] = json.dumps(report).encode()
    with pytest.raises(ValueError):
        review(
            freeze,
            packet,
            lambda key: checked(data[key], key) if defect == "digest" else data[key],
            DAY,
        )


@pytest.mark.parametrize(
    "defect",
    [
        "wrong_model",
        "wrong_api",
        "reference_runtime",
        "no_calls_logged",
        "all_errors",
        "future_start",
        "budget",
        "provider",
        "executor",
        "requests",
        "unvalidated",
        "reused",
        "unfrozen",
        "identity",
        "cleanup",
        "consent",
        "activity",
        "reused_action",
        "publication",
        "deadline",
        "timing",
        "wait",
        "late",
        "expired",
        "withdrawn",
        "replay",
        "rehearsal",
        "development",
    ],
)
def test_detail_holds(defect):
    freeze, packet, data = sample()
    evidence = json.loads(data[packet.evidence])
    proofs = evidence["proofs"]

    def update(pin, **change):
        data[pin] = json.dumps(dict(json.loads(data[pin]), **change)).encode()

    report = packet.runs[2].report
    day = packet.days[2].receipt
    adapter = proofs["adapter_replay"]
    pair = proofs["authorized_event_season"]
    if defect == "future_start":
        update(freeze.starts.ast_to, started=4102444800)
    elif defect in {
        "wrong_model",
        "wrong_api",
        "reference_runtime",
        "no_calls_logged",
        "all_errors",
    }:
        runtime = json.loads(data[report])["runtime"]
        call = runtime["model_usage"][0]
        if defect == "wrong_model":
            call["model"] = "different"
        elif defect == "wrong_api":
            call["provider"] = "claude"
        elif defect == "reference_runtime":
            runtime["planner"] = "reference"
        elif defect == "no_calls_logged":
            runtime["model_usage"] = []
        else:
            call["error_type"] = "TimeoutError"
        update(report, runtime=runtime)
    elif defect == "budget":
        update(report, runtime=dict(live=True, model_calls=301))
    elif defect == "provider":
        update(report, provider="claude")
    elif defect == "executor":
        update(report, evaluator_sha256="b" * 64)
    elif defect == "requests":
        update(report, request_count=219)
    elif defect == "unvalidated":
        results = json.loads(data[report])["results"]
        for mode in ("json", "sse"):
            del results[0]["modes"][mode][0]["payload"]["claim_validation"]
        update(report, results=results)
    elif defect == "reused":
        update(report, execution_id="execution-run1")
    elif defect == "unfrozen":
        update(report, pilot_freeze=None)
    elif defect == "identity":
        update(proofs["workspace_isolation"], owners=["1" * 64] * 2)
    elif defect == "cleanup":
        update(day, cleanup_verified=False)
    elif defect == "consent":
        update(
            day,
            participants=dict.fromkeys(json.loads(data[day])["participants"], False),
        )
    elif defect == "activity":
        update(day, completed=["a" * 64] * 2)
    elif defect == "reused_action":
        prior = json.loads(data[packet.days[1].receipt])
        update(day, completed=prior["completed"], approvals=prior["approvals"])
    elif defect == "publication":
        update(day, publication_id="different")
    elif defect == "deadline":
        update(packet.operations, missing_watch=["2026-06-01"])
    elif defect == "timing":
        update(packet.evidence, work_minutes=dict(evidence["work_minutes"], ast_to=1))
    elif defect == "wait":
        update(adapter, external_waits=json.loads(data[adapter])["external_waits"] * 2)
    elif defect == "late":
        update(adapter, finished="2026-06-01T17:00:01Z")
    elif defect == "expired":
        update(pair, expires_at="2026-06-28T00:00:00Z")
    elif defect == "withdrawn":
        update(pair, status="hold")
    elif defect == "replay":
        update(json.loads(data[pair])["inputs"][1]["receipt"], holds=["bad-game"])
    elif defect == "rehearsal":
        update(freeze.starts.ast_to, author="rehearsal")
        update(
            json.loads(data[proofs["supported_metric_parity"]])["ast_to"],
            author="rehearsal",
        )
    else:
        update(freeze.development, cases=json.loads(data[freeze.matrix])["cases"][:1])
    # Exercise semantic checks independently of the outer byte-integrity check.
    with pytest.raises(ValueError):
        review(freeze, packet, data.__getitem__, DAY)


def test_preflight_before_provider(tmp_path):
    from types import SimpleNamespace

    from scripts.evaluate_ask import application_hash, evaluator_hash, pilot_preflight

    freeze, _, data = sample()
    root = Path.cwd()
    freeze.code = application_hash(root)
    freeze.evaluator = evaluator_hash()
    raw = freeze.model_dump_json().encode()
    pin = hashlib.sha256(raw).hexdigest()
    data[pin] = raw
    for key in [pin, freeze.budget, freeze.development]:
        (tmp_path / key).write_bytes(data[key])
    (tmp_path / "cases.json").write_bytes(data[freeze.matrix])
    (tmp_path / "source.json").write_bytes(data[freeze.source])
    args = SimpleNamespace(
        pilot_directory=tmp_path,
        pilot_freeze=pin,
        code_root=root,
        input_dir=tmp_path,
        case=None,
        record_cassettes=False,
        replay_cassettes=False,
        reference=False,
        live=True,
        provider="openai",
        model="example",
        max_model_calls=300,
    )
    document = json.loads(data[freeze.matrix])
    pilot_preflight(args, tmp_path, document)
    args.max_model_calls = 301
    with pytest.raises(ValueError, match="call budget"):
        pilot_preflight(args, tmp_path, document)
    args.reference = True
    args.live = False
    (tmp_path / "source.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="freeze"):
        pilot_preflight(args, tmp_path, document)


def test_pilot_call_guard_survives_client_options():
    from types import SimpleNamespace

    from scripts.ask_eval.budget import BudgetClient, BudgetExceeded, CallBudget

    calls = []

    class Provider:
        def with_options(self, **kwargs):
            return self

        @property
        def responses(self):
            return self

        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_text="fixture")

    budget = CallBudget(1, approved=("openai", "example"))
    for provider, model in [
        ("claude", "example"),
        ("openai", "different"),
        ("openai", None),
    ]:
        client = BudgetClient(Provider(), budget, provider).with_options(timeout=5)
        with pytest.raises(BudgetExceeded):
            client.responses.create(model=model)
    assert not calls and budget.calls == 0
    BudgetClient(Provider(), budget, "openai").with_options(timeout=5).responses.create(
        model="example"
    )
    assert budget.calls == 1 and budget.records[0]["provider"] == "openai"
