"""Command-line interface: ``atlas``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .bench import PROTOCOLS
from .canonical import from_jsonable, to_jsonable


def _print_json(value) -> None:
    print(json.dumps(to_jsonable(value), indent=2, ensure_ascii=False))


def _registry(args):
    from .skills.registry import Registry  # noqa: PLC0415

    registry = Registry(
        home=Path(args.home) if args.home else None, builtin_root=Path(args.builtin) if args.builtin else None
    )
    if not registry.builtin_root.is_dir():
        # Never fail silently with an empty catalog: an installation without
        # the built-in skills cannot run any experiment.
        print(
            f"warning: built-in skill catalog not found at {registry.builtin_root}; "
            "reinstall rain-atlas or set ATLAS_BUILTIN_SKILLS",
            file=sys.stderr,
        )
    return registry


def cmd_skills_list(args) -> int:
    items = _registry(args).listings()
    if args.json:
        _print_json([{**item.__dict__, "path": str(item.path)} for item in items])
        return 0
    for item in items:
        flags = []
        if not item.enabled:
            flags.append("disabled")
        if not item.active:
            flags.append("inactive")
        if not item.approved:
            flags.append("unapproved")
        if item.problems:
            flags.append(f"{len(item.problems)} problem(s)")
        print(
            f"{item.name:<22} {item.version:<8} {item.trust:<9} {item.domain or '-':<20} "
            f"{', '.join(item.capabilities)}{'  [' + ', '.join(flags) + ']' if flags else ''}"
        )
    return 0


def cmd_skills_inspect(args) -> int:
    reg = _registry(args)
    matches = [
        i
        for i in reg.listings()
        if i.name == args.name and (args.version is None or i.version == args.version)
    ]
    if not matches:
        print(f"no skill named {args.name}", file=sys.stderr)
        return 1
    from .skills.catalog import load_source  # noqa: PLC0415

    for item in matches:
        src = load_source(item.path)
        _print_json(
            {
                "name": item.name,
                "version": item.version,
                "trust": item.trust,
                "enabled": item.enabled,
                "active": item.active,
                "approved": item.approved,
                "path": str(item.path),
                "content_hash": item.content_hash,
                "problems": item.problems,
                "manifest": src.manifest.raw if src.manifest else None,
            }
        )
    return 0


def cmd_skills_validate(args) -> int:
    from .skills.catalog import load_catalog  # noqa: PLC0415

    bad = 0
    for path in args.paths:
        for src in load_catalog(Path(path)):
            status = "ok" if src.ok else "INVALID"
            print(f"{status:<8} {src.name} ({src.path})")
            for problem in src.problems:
                print(f"           - {problem}")
            bad += not src.ok
    return 1 if bad else 0


def _example_check(runs_dir: Path):
    from .skills.examples import run_example  # noqa: PLC0415

    def check(ref) -> list[str]:
        problems = []
        for example in ref.manifest.examples:
            result, found = run_example(ref, example, runs_dir)
            problems += [f"{example['name']}: {p}" for p in found]
        return problems

    return check


def cmd_skills_test(args) -> int:
    from .exec.runner import SkillRef  # noqa: PLC0415
    from .skills.catalog import load_source  # noqa: PLC0415
    from .skills.examples import run_example  # noqa: PLC0415

    reg = _registry(args)
    runs_dir = Path(args.runs_dir)
    targets = []
    for name in args.names or [i.name for i in reg.listings() if i.active]:
        path = Path(name)
        if path.is_dir():
            src = load_source(path)
            if not src.ok:
                print(f"INVALID {src.name}: {'; '.join(src.problems)}")
                return 1
            targets.append(
                SkillRef(src.name, src.manifest.version, src.path, src.manifest, src.content_hash, "local")
            )
        else:
            targets.append(reg.get(name))
    failed = 0
    for ref in targets:
        for example in ref.manifest.examples:
            result, problems = run_example(ref, example, runs_dir)
            print(
                f"{'PASS' if not problems else 'FAIL'} {ref.name}@{ref.version} {example['name']} "
                f"({result.status}, {result.wall_s:.1f}s)"
            )
            for problem in problems:
                print(f"     - {problem}")
            failed += bool(problems)
    return 1 if failed else 0


def cmd_skills_install(args) -> int:
    print(_registry(args).install(Path(args.path), trust="untrusted" if args.untrusted else "local"))
    return 0


def cmd_skills_upgrade(args) -> int:
    reg = _registry(args)
    print(
        reg.upgrade(
            Path(args.path),
            check=_example_check(Path(args.runs_dir)),
            trust="untrusted" if args.untrusted else "local",
        )
    )
    return 0


def cmd_skills_approve(args) -> int:
    print(_registry(args).approve(args.name, args.version, args.hash_prefix))
    return 0


def cmd_skills_enable(args) -> int:
    print(_registry(args).set_enabled(args.name, args.command == "enable"))
    return 0


def cmd_skills_remove(args) -> int:
    print(_registry(args).remove(args.name, args.version, force=args.force))
    return 0


def cmd_skills_select(args) -> int:
    refs = _registry(args).select(args.capability)
    if not refs:
        print(f"no enabled, approved skill provides {args.capability}")
        return 1
    for ref in refs:
        print(f"{ref.name}@{ref.version} ({ref.trust}, {ref.manifest.determinism})")
    return 0


def cmd_run(args) -> int:
    from .exec.runner import run_skill  # noqa: PLC0415

    reg = _registry(args)
    ref = reg.get(args.skill, args.version)
    inputs = json.loads(Path(args.inputs).read_text(encoding="utf-8"))
    files = {}
    for item in args.file or []:
        name, _, path = item.partition("=")
        if not path:
            print("--file takes NAME=PATH", file=sys.stderr)
            return 2
        files[name] = Path(path)
    result = run_skill(ref, inputs, seed=args.seed, runs_dir=Path(args.runs_dir), files=files)
    record = result.record()
    record["run_dir"] = str(result.run_dir)
    _print_json(record)
    return 0 if result.ok else 1


def cmd_experiment_run(args) -> int:
    from .experiments import spectral_recovery  # noqa: PLC0415

    if args.name == "synchronization":
        from .experiments import synchronization

        summary = synchronization.run(
            Path(args.root),
            synchronization.Settings(
                replicates=args.replicates if args.replicates is not None else 12, figures=not args.no_figures
            ),
            registry=_registry(args),
            progress=lambda message: print(message, flush=True),
        )
        for item in summary["acceptance"]:
            print(f"{item['id']} {'PASS' if item['passed'] else 'FAIL'} {item['criterion']}")
        print(f"report: {summary['report_path']}")
        print(f"observatory: {summary['observatory_path']}")
        return 0 if all(a["passed"] for a in summary["acceptance"]) else 1
    if args.name == "orrery":
        from .experiments import orrery

        summary = orrery.run(
            Path(args.root),
            orrery.Settings(figures=not args.no_figures),
            registry=_registry(args),
            progress=lambda message: print(message, flush=True),
        )
        for item in summary["acceptance"]:
            print(f"{item['id']} {'PASS' if item['passed'] else 'FAIL'} {item['criterion']}")
        print(f"report: {summary['report_path']}")
        print(f"observatory: {summary['observatory_path']}")
        return 0 if all(a["passed"] for a in summary["acceptance"]) else 1
    if args.name != "spectral-recovery":
        print(
            f"unknown experiment {args.name!r}; available: spectral-recovery, synchronization, orrery",
            file=sys.stderr,
        )
        return 2
    settings = spectral_recovery.Settings(
        mode=args.mode,
        realizations=args.realizations,
        replicates=args.replicates if args.replicates is not None else 10,
        figures=not args.no_figures,
        bundle=not args.no_bundle,
    )
    summary = spectral_recovery.run(
        Path(args.root),
        settings,
        registry=_registry(args),
        progress=lambda message: print(message, flush=True),
    )
    print()
    print(summary["answer"])
    for item in summary["acceptance"]:
        print(f"  {item['id']} {'PASS' if item['passed'] else 'FAIL'}  {item['detail'][:160]}")
    print(f"report: {summary['report_path']}")
    if summary.get("bundle_path"):
        print(f"bundle: {summary['bundle_path']}")
    return 0 if all(item["passed"] for item in summary["acceptance"]) else 1


def cmd_ledger_verify(args) -> int:
    from .ledger.store import Ledger  # noqa: PLC0415

    path = Path(args.path)
    if not (path / "log.jsonl").exists():
        print(f"{path} is not a ledger (no log.jsonl)", file=sys.stderr)
        return 2
    ledger = Ledger(path)
    problems = ledger.verify()
    if problems:
        print(f"{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    count = sum(1 for _ in ledger.entries())
    print(f"ok: {count} record(s); chain, object hashes and record rules verified")
    return 0


def cmd_ledger_show(args) -> int:
    from .ledger.store import Ledger  # noqa: PLC0415

    ledger = Ledger(Path(args.path))
    entries = [e for e in ledger.entries(args.kind)]
    for entry in entries[-args.limit :] if args.limit else entries:
        record = ledger.get_json(entry.object)
        text = (
            record.get("statement")
            or record.get("text")
            or record.get("purpose")
            or record.get("label")
            or ""
        )
        print(f"{entry.seq:>5} {entry.kind:<15} {entry.object[7:19]}  {str(text)[:100]}")
        if args.full:
            _print_json(from_jsonable(record))
    return 0


def cmd_env(args) -> int:
    from .exec import environment  # noqa: PLC0415
    from .exec.policy import HostPolicy  # noqa: PLC0415

    _print_json(
        {
            "environment": environment.describe(),
            "host_policy": HostPolicy().__dict__,
            "isolation": "Windows job object" if sys.platform == "win32" else "setrlimit + process group",
            "guard": "Python audit hooks (policy enforcement, not an OS sandbox)",
        }
    )
    return 0


def cmd_observatory(args) -> int:
    from .observatory.export import export, export_release

    if args.command == "release-plan":
        from .observatory.release_planner import plan_replay
        from .observatory.releases import release_board

        _print_json(plan_replay(release_board(Path(args.evidence)), args.snapshot))
        return 0
    if args.command == "release-board":
        print(export_release(Path(args.evidence), Path(args.out)))
        return 0
    evidence = Path(args.release_evidence) if args.release_evidence else None
    print(export(Path(args.ledger), Path(args.out), registry=_registry(args), release_evidence=evidence))
    return 0


def cmd_proposal(args) -> int:
    from .agents.proposals import load_proposal, register, validate_proposal
    from .ledger.store import Ledger

    registry = _registry(args)
    data = load_proposal(Path(args.file), registry)
    if args.command == "inspect":
        _print_json(
            {
                "digest": validate_proposal(data, registry),
                "proposal": data,
                "execution": "none",
                "approval": "required",
            }
        )
    else:
        print(register(data, Ledger(Path(args.ledger)), registry))
        print("Registered only. No execution or approval has occurred.")
    return 0


def cmd_benchmark(args) -> int:
    from .bench.lab import run

    result = run(Path(args.root), args.trials, registry=_registry(args), protocol=args.protocol)
    print(result["path"])
    return 0


def cmd_ledger_search(args) -> int:
    from .ledger.index import search
    from .ledger.store import Ledger

    if not (Path(args.path) / "log.jsonl").is_file():
        raise ValueError("not a ledger (no log.jsonl)")
    _print_json(search(Ledger(Path(args.path)), args.query, kind=args.kind, limit=args.limit))
    return 0


def cmd_recover(args) -> int:
    from .ledger.recovery import recover

    print(recover(Path(args.path), Path(args.out)).root)
    return 0


def cmd_approve(args) -> int:
    from .agents.lab import Lab
    from .ledger.store import Ledger

    if not (Path(args.ledger) / "log.jsonl").is_file():
        raise ValueError("not a ledger (no log.jsonl)")
    ledger = Ledger(Path(args.ledger))
    if ledger.verify():
        raise ValueError("approval requires a verified ledger")
    if not any(e.object == args.experiment for e in ledger.entries("preregistration")):
        raise ValueError("experiment must identify a preregistration")
    if len(args.digest) < 8 or not args.experiment.removeprefix("sha256:").startswith(args.digest):
        raise ValueError("--digest must match at least 8 hex digits of the reviewed preregistration")
    if args.scope != "all":
        _registry(args).get(args.scope)
    print(
        Lab(ledger, _registry(args), ledger.root.parent / "runs")
        .approve(args.experiment, args.operator, args.scope)
        .object
    )
    return 0


def cmd_integration(args) -> int:
    if args.command == "luca-quarantine":
        from .adapters.luca import quarantine

        print(quarantine(Path(args.file), Path(args.out)))
    else:
        from .adapters.rain import export
        from .ledger.store import Ledger

        if not (Path(args.ledger) / "log.jsonl").is_file():
            raise ValueError("not a ledger (no log.jsonl)")
        print(
            export(
                Ledger(Path(args.ledger)), args.experiment, args.rain_id, args.rain_version, Path(args.out)
            )
        )
    return 0


def _firmware_trust(args) -> dict:
    trust: dict = {}
    if getattr(args, "manifest", None):
        trust["manifest"] = args.manifest
    if getattr(args, "signature", None):
        trust["signature"] = args.signature
        trust["public_key"] = args.public_key
        trust["signed_target"] = args.signed_target or args.source
        trust["algorithm"] = args.algorithm
    return trust


def _ingest_cli(source: str, tmp: str):
    from .blackglass.ingest import ingest  # noqa: PLC0415

    return ingest(Path(source), Path(tmp) / "work")


def cmd_firmware_analyze(args) -> int:
    from .blackglass import experiment  # noqa: PLC0415

    summary = experiment.run(
        Path(args.source),
        Path(args.root),
        label=args.label,
        trust=_firmware_trust(args) or None,
        native_snapshots=[Path(p) for p in args.native_snapshot],
        progress=lambda message: print(message, flush=True),
    )
    print()
    for item in summary["acceptance"]:
        print(f"  {item['id']} {'PASS' if item['passed'] else 'FAIL'}  {item['criterion']}")
    print(f"verdicts: {summary['verdicts']}")
    print(f"report: {summary['report_path']}")
    print(f"observatory: {summary['observatory_path']}")
    return 0 if all(item["passed"] for item in summary["acceptance"]) else 1


def cmd_firmware_inventory(args) -> int:
    import tempfile  # noqa: PLC0415
    from dataclasses import asdict  # noqa: PLC0415

    from .blackglass.inventory import build_inventory  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        components = build_inventory(_ingest_cli(args.source, tmp))
        if args.json:
            _print_json([asdict(c) for c in components])
        else:
            for c in components:
                extra = c.detail.get("machine", "") if c.kind == "elf" else ""
                print(f"{c.kind:<16} {c.size:>10} {c.sha256[7:19]}  {c.path} {extra}")
    return 0


def cmd_firmware_diff(args) -> int:
    import tempfile  # noqa: PLC0415
    from dataclasses import asdict  # noqa: PLC0415

    from .blackglass.analyze import analyze  # noqa: PLC0415
    from .blackglass.diff import diff_reports  # noqa: PLC0415
    from .blackglass.report import render_diff_markdown  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
        base = analyze(_ingest_cli(args.base, t1))
        target = analyze(_ingest_cli(args.target, t2))
    diff = diff_reports(base, target)
    if args.json:
        _print_json(asdict(diff))
    else:
        print(render_diff_markdown(diff), end="")
    return 0


def cmd_firmware_unpack(args) -> int:
    from .blackglass.nested import unpack_member  # noqa: PLC0415

    _print_json(unpack_member(Path(args.source), args.member, Path(args.out)))
    return 0


def cmd_firmware_verify(args) -> int:
    import tempfile  # noqa: PLC0415

    from .blackglass.verification import (  # noqa: PLC0415
        load_manifest,
        verify_hash_manifest,
        verify_signature_files,
    )

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        if args.manifest:
            results.append(
                verify_hash_manifest(_ingest_cli(args.source, tmp), load_manifest(Path(args.manifest)))
            )
        if args.signature:
            results.append(
                verify_signature_files(
                    Path(args.signed_target or args.source),
                    Path(args.signature),
                    Path(args.public_key),
                    algorithm=args.algorithm,
                )
            )
    if not results:
        print("no trust anchor supplied (--manifest or --signature)", file=sys.stderr)
        return 2
    for r in results:
        print(f"{r.status.upper():<12} {r.method:<24} {r.detail}")
    return 0 if all(r.status == "verified" for r in results) else 1


def cmd_firmware_report(args) -> int:
    from .blackglass.report import render_markdown  # noqa: PLC0415

    data = json.loads(Path(args.analysis).read_text(encoding="utf-8"))
    print(render_markdown(data), end="")
    return 0


def cmd_firmware_inspect(args) -> int:
    from .blackglass.inspect import Inspector  # noqa: PLC0415

    insp = Inspector.from_json(Path(args.analysis))
    _print_json(
        insp.query(
            args.query,
            kind=args.kind,
            min_confidence=args.min_confidence,
            max_confidence=args.max_confidence,
        )
    )
    return 0


def cmd_firmware_routines(args) -> int:
    from .blackglass.explorer import load_reconstruction, summary  # noqa: PLC0415

    observations = load_reconstruction(Path(args.reconstruction))
    if args.json:
        _print_json(summary(observations))
    else:
        for o in observations:
            print(
                f"{o.entry:>12}  {o.name:<32} size={o.size:<6} calls={len(o.call_targets()):<4} facts={len(o.facts)}"
            )
    return 0


def cmd_firmware_reconstruct(args) -> int:
    from .blackglass.behavior import validate  # noqa: PLC0415
    from .blackglass.reconstructions import available, reconstructed  # noqa: PLC0415

    data_dir = Path(args.data) if args.data else None
    names = args.routine or list(available())
    bundles = [reconstructed(name, data_dir) for name in names]
    results = [validate(b) for b in bundles]
    ledger_refs = None
    if args.root:
        from .blackglass.reconstruction_ledger import record_reconstruction  # noqa: PLC0415
        from .ledger.store import Ledger  # noqa: PLC0415

        ledger = Ledger(Path(args.root) / "ledger")
        ledger_refs = record_reconstruction(ledger, bundles)
    if args.json:
        _print_json(
            {
                "routines": [
                    {
                        "routine": r.routine,
                        "binary": r.binary,
                        "binary_sha256": r.binary_sha256,
                        "vectors": f"{r.passed}/{r.total}",
                        "evidence_consistent": r.behaviour_consistent,
                        "validated": r.validated,
                    }
                    for r in results
                ],
                "ledger": ledger_refs,
            }
        )
    else:
        for r in results:
            mark = "VALIDATED" if r.validated else "NOT-VALIDATED"
            print(f"{r.routine:<10} {mark:<14} vectors {r.passed}/{r.total}  evidence={r.consistency_detail}")
        if ledger_refs is not None:
            print(f"ledger: {ledger_refs['report']}  problems: {ledger_refs['problems']}")
    return 0 if all(r.validated for r in results) else 1


def cmd_firmware_evolution(args) -> int:
    from .blackglass.evolution import analyze_evolution  # noqa: PLC0415
    from .blackglass.explorer import load_reconstruction  # noqa: PLC0415

    base = load_reconstruction(Path(args.base))
    target = load_reconstruction(Path(args.target))
    result = analyze_evolution(base, target, base_label=args.base, target_label=args.target)
    _print_json(result)
    return 0


def cmd_rain_slice(args) -> int:
    from .rain import run_vertical_slice  # noqa: PLC0415

    result = run_vertical_slice(
        Path(args.root),
        seed=args.seed,
        true_model=args.model,
        max_experiments=args.max_experiments,
    )
    if getattr(args, "json", False):
        _print_json(result.to_dict())
        return 0 if result.ledger_verified else 1
    print(f"mission {result.mission_id}: {result.mission_status}")
    print(f"preferred model: {result.preferred_model} (decided={result.decided})")
    print(f"experiments: {len(result.experiments)}  replication: {result.replication}")
    print(f"memory: {result.memory_statistics}")
    print(f"traces: {result.trace_count}  ledger verified: {result.ledger_verified}")
    return 0 if result.ledger_verified else 1


def cmd_rain_central(args) -> int:
    from .rain import run_central_experiment  # noqa: PLC0415

    result = run_central_experiment(
        Path(args.root), protocol=args.protocol, programs=args.programs, missions_per_program=args.missions
    )
    if getattr(args, "json", False):
        _print_json(result.to_dict())
        return 0 if result.ledger_verified else 1
    if args.protocol == "v2":
        print(
            f"protocol {result.protocol}: {result.programs_per_regime} programs per regime x "
            f"{result.missions_per_program} missions"
        )
        print(
            f"{'arm':<17} {'regime':<11} {'exp/mission':>11} {'false':>7} {'undecided':>9} {'quarantines':>11}"
        )
        for arm, by_regime in result.summaries.items():
            for regime in ("stationary", "shifting"):
                s = by_regime[regime]
                print(
                    f"{arm:<17} {regime:<11} {s.mean_experiments:>11.3f} "
                    f"{s.false_conclusions / s.missions:>7.1%} {s.missions - s.decided:>9} {s.quarantines:>11}"
                )
        from .rain.experiment import _describe  # noqa: PLC0415

        for hypothesis_id, record in result.hypotheses.items():
            print(f"{hypothesis_id}: {record['verdict'].upper():<12} {_describe(hypothesis_id, record)}")
        control = result.ordering_control
        print(
            f"ordering control: {control['identical']}/{control['missions']} missions identical "
            "to a fixed high-to-low sweep"
        )
        print(f"elapsed {result.elapsed_s:.2f}s  ledger verified: {result.ledger_verified}")
        return 0 if result.ledger_verified else 1
    for name, arm in result.arms.items():
        print(
            f"{name:<22} experiments={arm.total_experiments:<4} "
            f"mean/mission={arm.mean_experiments:<6} decided={arm.decided:<3} "
            f"false={arm.false_conclusions:<2} replication={arm.replication_successes}/{arm.replications}"
        )
    for hypothesis_id, record in result.hypotheses.items():
        state = "SUPPORTED" if record["passed"] else "NOT SUPPORTED"
        print(f"{hypothesis_id}: {state}  {record['measured']}")
    print(f"elapsed {result.elapsed_s:.2f}s  ledger verified: {result.ledger_verified}")
    return 0 if result.ledger_verified else 1


def cmd_rain_consolidation(args) -> int:
    from .rain.consolidation import run

    result = run(Path(args.root), programs=args.programs, seed=args.seed)
    _print_json(result)
    return 0 if result["ledger_verified"] else 1


# -- autonomous research ----------------------------------------------------------


def _research_paths(args):
    root = Path(args.root)
    return root, root / "charter.json"


def cmd_research_init(args) -> int:
    from .research import charter as charter_mod  # noqa: PLC0415

    root, path = _research_paths(args)
    root.mkdir(parents=True, exist_ok=True)
    if path.exists() and not args.force:
        print(f"{path} exists; edit it, or pass --force to overwrite it with the default charter")
        return 1
    overrides = {}
    if args.problems is not None:
        overrides["budgets.benchmark_problems_per_family"] = args.problems
    if args.ollama_model:
        overrides["environment.model_provider"] = {
            "kind": "ollama",
            "url": args.ollama_url,
            "model": args.ollama_model,
        }
    charter_mod.save(charter_mod.default_charter(**overrides), path)
    print(f"wrote {path}")
    print("review the question, design space, methods, budgets and environment, then approve it with:")
    print(f"  atlas research approve --root {root} --operator YOUR-NAME")
    return 0


def cmd_research_approve(args) -> int:
    from .ledger.store import Ledger  # noqa: PLC0415
    from .research import charter as charter_mod  # noqa: PLC0415
    from .research.investigation import approve_charter, record_charter  # noqa: PLC0415

    root, path = _research_paths(args)
    charter = charter_mod.load(Path(args.charter) if args.charter else path)
    ledger = Ledger(root / "ledger")
    ref = record_charter(ledger, charter, created_by={"role": "operator", "generation": "human"})
    approve_charter(ledger, ref, operator=args.operator, generation="human", comment=args.comment or "")
    print(
        f"charter {charter_mod.digest(charter)[:23]} approved by {args.operator} (local attestation, not an identity proof)"
    )
    print(f"next: atlas research run --root {root}")
    return 0


def _print_investigation(result: dict) -> None:
    print(f"preregistration {result['preregistration'][:23]}")
    for m in result["missions"]:
        print(f"  {m['mission']:<20} {m['verdict']:<12} {m['stop']:<20} {m['experiments']} experiments")
    if result["benchmark"]:
        print("  held-out benchmark: " + "  ".join(f"{k}={v}" for k, v in result["benchmark"].items()))
    a = result["answer"]
    print(f"answer: {a['verdict'].upper()} — {a['summary']}")
    for p in result["pending_escalations"]:
        print(f"  escalation pending: {p['request_id']} ({p['kind']}, {p['mission']}): {p['reason']}")
    for name, path in result["reports"].items():
        print(f"  {name}: {path}")
    print(f"ledger problems: {len(result['ledger_problems'])}  elapsed {result['elapsed_s']:.1f}s")


def cmd_research_run(args) -> int:
    from .research.investigation import investigate  # noqa: PLC0415

    result = investigate(
        Path(args.root),
        per_family=args.problems,
        workers=args.workers,
        progress=lambda m: print(f".. {m}", flush=True),
    )
    if getattr(args, "json", False):
        _print_json(result)
    else:
        _print_investigation(result)
    return 0 if not result["ledger_problems"] else 1


def cmd_research_demo(args) -> int:
    from .ledger.store import Ledger  # noqa: PLC0415
    from .research import charter as charter_mod  # noqa: PLC0415
    from .research.investigation import approve_charter, investigate, record_charter  # noqa: PLC0415

    root, path = _research_paths(args)
    root.mkdir(parents=True, exist_ok=True)
    overrides = {}
    if args.problems is not None:
        overrides["budgets.benchmark_problems_per_family"] = args.problems
    if not path.exists():
        charter_mod.save(charter_mod.default_charter(**overrides), path)
    charter = charter_mod.load(path)
    ledger = Ledger(root / "ledger")
    ref = record_charter(ledger, charter, created_by={"role": "operator", "generation": "scripted"})
    approve_charter(
        ledger,
        ref,
        operator="demo-operator-proxy",
        generation="scripted",
        comment="a scripted proxy approved the default charter for this demonstration; "
        "it is not a human attestation",
    )
    print("demonstration: the charter was approved by a scripted proxy, labeled as such in the ledger")
    result = investigate(root, workers=args.workers, progress=lambda m: print(f".. {m}", flush=True))
    _print_investigation(result)
    return 0 if not result["ledger_problems"] else 1


def cmd_research_status(args) -> int:
    from .ledger.store import Ledger  # noqa: PLC0415
    from .research.investigation import approved_charter, pending_escalations  # noqa: PLC0415
    from .research.journal import mission_events  # noqa: PLC0415

    ledger = Ledger(Path(args.root) / "ledger")
    problems = ledger.verify()
    print(
        f"ledger: {len(list(ledger.entries()))} records, {'verifies' if not problems else 'PROBLEMS: ' + problems[0]}"
    )
    try:
        ref, charter = approved_charter(ledger)
        print(f"charter approved: {charter['title']}")
    except RuntimeError as exc:
        print(f"charter: {exc}")
        return 1
    missions = sorted({r["mission"] for _, r in ledger.records("research")})
    for m in missions:
        events = mission_events(ledger, m)
        stop = next((e for e in reversed(events) if e["event"] == "stop"), None)
        state = (
            f"stopped ({stop['reason']}, {stop['experiments']} experiments)"
            if stop
            else f"in progress ({len(events)} events)"
        )
        print(f"  {m:<20} {state}")
    bench = list(ledger.records("verdict"))
    labels = {r.get("label"): r["verdict"] for _, r in bench if r.get("label")}
    if labels:
        print("  verdicts: " + "  ".join(f"{k}={v}" for k, v in sorted(labels.items()) if k.startswith("H")))
    for p in pending_escalations(ledger):
        print(f"  escalation pending: {p['request_id']} ({p['kind']}, {p['mission']}): {p['reason']}")
    return 0 if not problems else 1


def cmd_research_authorize(args) -> int:
    from .ledger.store import Ledger  # noqa: PLC0415
    from .research.investigation import authorize  # noqa: PLC0415

    ledger = Ledger(Path(args.root) / "ledger")
    decision = "deny" if args.deny else "approve"
    authorize(
        ledger,
        args.request,
        operator=args.operator,
        decision=decision,
        experiments=args.experiments,
        comment=args.comment or "",
    )
    print(f"recorded {decision} of {args.request} by {args.operator} (local attestation)")
    if decision == "approve":
        print(f"continue with: atlas research resume --root {args.root}")
    return 0


def cmd_research_benchmark(args) -> int:
    from .research.benchmark import evaluate, run_benchmark, summarize  # noqa: PLC0415

    results = run_benchmark(
        args.split, args.problems, workers=args.workers, out=Path(args.root) if args.root else None
    )
    summary = summarize(results)
    hyps = evaluate(results)
    if args.json:
        _print_json({"summary": summary, "hypotheses": hyps})
        return 0
    print(f"{'arm':<26} {'censored':>8} {'used':>6} {'correct':>8} {'false':>6} {'unresolved':>10}")
    for arm, e in summary.items():
        print(
            f"{arm:<26} {e['efficiency']['mean']:>8.2f} {e['experiments']['mean']:>6.2f} "
            f"{e['correct']['rate']:>8.2f} {e['false']['rate']:>6.3f} {e['unresolved']['rate']:>10.2f}"
        )
    for hid in ("H1", "H2", "H3", "H4", "H5", "H6", "H7"):
        print(f"{hid}: {hyps[hid]['verdict']}")
    if args.split != "held-out":
        print(
            "note: development-split results tune the system; they are not evidence for the preregistered claims"
        )
    return 0


def cmd_claims_verify(args) -> int:
    from .claims.verify import ledger_json, render_markdown, verify_portfolio  # noqa: PLC0415

    manifest = Path(args.manifest)
    out = Path(args.out) if args.out else manifest.parent
    ledger = verify_portfolio(
        manifest,
        checkouts=Path(args.checkouts) if args.checkouts else None,
        fetch=Path(args.fetch) if args.fetch else None,
        heads=args.heads,
        progress=lambda name: print(f"checking {name}", file=sys.stderr),
    )
    files = {out / "ledger.json": ledger_json(ledger), out / "LEDGER.md": render_markdown(ledger)}
    stale = []
    if args.write:
        out.mkdir(parents=True, exist_ok=True)
        for path, text in files.items():
            path.write_text(text, encoding="utf-8", newline="\n")
    elif args.check:
        for path, text in files.items():
            committed = path.read_text(encoding="utf-8") if path.is_file() else None
            if path.suffix == ".json":
                same = committed is not None and json.loads(committed) == json.loads(text)
            else:
                same = committed is not None and committed.replace("\r\n", "\n") == text
            if not same:
                stale.append(path)
    if args.json:
        _print_json(ledger)
    else:
        for row in ledger["repositories"]:
            counts = ", ".join(f"{n} {v.lower()}" for v, n in row["counts"].items() if n)
            print(f"{row['name']:<28} {row['commit'][:7]}  {row['status']}{': ' + counts if counts else ''}")
        totals = ledger["totals"]
        print(f"{sum(totals.values())} claims; {ledger['failing']} need attention")
    for path in stale:
        print(f"STALE: {path} differs from this run; rerun with --write and review the diff", file=sys.stderr)
    return 1 if ledger["failing"] or stale else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atlas",
        description="R.A.I.N. ATLAS: local-first scientific skills, "
        "bounded execution and an append-only evidence ledger.",
    )
    parser.add_argument("--version", action="version", version=f"rain-atlas {__version__}")
    parser.add_argument(
        "--home", help="ATLAS home for installed skills (default: $ATLAS_HOME or ~/.rain-atlas)"
    )
    parser.add_argument("--builtin", help="built-in skills directory (default: the repository's skills/)")
    sub = parser.add_subparsers(dest="group", required=True)

    from .guard.cli import register as register_guard
    from .review.cli import register as register_review

    register_review(sub)
    register_guard(sub)

    p = sub.add_parser("benchmark", help="execute a registered scientific benchmark")
    p.add_argument("--root", required=True)
    p.add_argument("--protocol", choices=PROTOCOLS, default="spectral-stress")
    p.add_argument("--trials", type=int, help="trials per case (stress: 12, calibration: 128 by default)")
    p.set_defaults(func=cmd_benchmark)

    p = sub.add_parser("approve", help="append a local operator attestation; never executes a proposal")
    p.add_argument("ledger")
    p.add_argument("experiment")
    p.add_argument("--digest", required=True)
    p.add_argument("--operator", required=True)
    p.add_argument("--scope", default="all")
    p.set_defaults(func=cmd_approve)

    adapters = sub.add_parser(
        "integration", help="local export or quarantine; never contacts external runtimes"
    )
    asub = adapters.add_subparsers(dest="command", required=True)
    p = asub.add_parser("rain-export")
    p.add_argument("ledger")
    p.add_argument("experiment")
    p.add_argument("--rain-id", required=True)
    p.add_argument("--rain-version", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_integration)
    p = asub.add_parser("luca-quarantine")
    p.add_argument("file")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_integration)

    obs = sub.add_parser("observatory", help="export a verified offline read-only research view")
    osub = obs.add_subparsers(dest="command", required=True)
    p = osub.add_parser("export")
    p.add_argument("ledger", help="explicit source ledger directory")
    p.add_argument("--out", required=True, help="new output directory; never overwrites")
    p.add_argument("--release-evidence", help="attach a saved release replay to the research view")
    p.set_defaults(func=cmd_observatory)
    p = osub.add_parser("release-board", help="replay saved release checks in a local browser")
    p.add_argument("evidence", help="versioned JSON snapshot of pull request checks")
    p.add_argument("--out", required=True, help="new output directory; never overwrites")
    p.set_defaults(func=cmd_observatory)

    p = osub.add_parser("release-plan", help="evaluate local work packages from a saved release")
    p.add_argument("evidence", help="versioned JSON snapshot of pull request checks")
    p.add_argument("--snapshot", type=int, required=True, help="recorded revision number starting at 1")
    p.set_defaults(func=cmd_observatory)

    proposal = sub.add_parser("proposal", help="inspect or register a proposal; never executes it")
    psub = proposal.add_subparsers(dest="command", required=True)
    for command in ("inspect", "register"):
        p = psub.add_parser(command)
        p.add_argument("file")
        if command == "register":
            p.add_argument("--ledger", required=True)
        p.set_defaults(func=cmd_proposal)

    skills = sub.add_parser("skills", help="list, validate, test, install and manage skills")
    ssub = skills.add_subparsers(dest="command", required=True)
    p = ssub.add_parser("list", help="list built-in and installed skills")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_skills_list)
    p = ssub.add_parser("inspect", help="show one skill's manifest and status")
    p.add_argument("name")
    p.add_argument("--version")
    p.set_defaults(func=cmd_skills_inspect)
    p = ssub.add_parser("validate", help="validate skill directories or catalogs")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_skills_validate)
    p = ssub.add_parser("test", help="run skills' examples in the bounded executor")
    p.add_argument("names", nargs="*", help="skill names or directories (default: all active skills)")
    p.add_argument("--runs-dir", default="atlas-data/example-runs")
    p.set_defaults(func=cmd_skills_test)
    p = ssub.add_parser("install", help="install a skill directory (never overwrites)")
    p.add_argument("path")
    p.add_argument("--untrusted", action="store_true", help="install as untrusted (needs approve before use)")
    p.set_defaults(func=cmd_skills_install)
    p = ssub.add_parser("upgrade", help="install a newer version; activate it only if its examples pass")
    p.add_argument("path")
    p.add_argument("--untrusted", action="store_true")
    p.add_argument("--runs-dir", default="atlas-data/example-runs")
    p.set_defaults(func=cmd_skills_upgrade)
    p = ssub.add_parser("approve", help="approve an untrusted install, pinned to its content hash")
    p.add_argument("name")
    p.add_argument("version")
    p.add_argument("hash_prefix", help="at least 8 hex digits of the skill's content hash")
    p.set_defaults(func=cmd_skills_approve)
    for name in ("enable", "disable"):
        p = ssub.add_parser(name, help=f"{name} a skill by name")
        p.add_argument("name")
        p.set_defaults(func=cmd_skills_enable)
    p = ssub.add_parser("remove", help="move an installed version to the registry trash")
    p.add_argument("name")
    p.add_argument("version")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_skills_remove)
    p = ssub.add_parser("select", help="show which skills provide a capability, best first")
    p.add_argument("capability")
    p.set_defaults(func=cmd_skills_select)

    p = sub.add_parser("run", help="run one skill on a JSON inputs file (not recorded in a ledger)")
    p.add_argument("skill")
    p.add_argument("--inputs", required=True)
    p.add_argument("--file", action="append", help="NAME=PATH to copy into the run's input directory")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--version")
    p.add_argument("--runs-dir", default="atlas-data/runs")
    p.set_defaults(func=cmd_run)

    exp = sub.add_parser("experiment", help="run registered experiments")
    esub = exp.add_subparsers(dest="command", required=True)
    p = esub.add_parser("run", help="execute an experiment end to end")
    p.add_argument("name", help="spectral-recovery or synchronization")
    p.add_argument("--mode", choices=("fixed", "blinded"), default="fixed")
    p.add_argument("--root", default="atlas-data/spectral-recovery")
    p.add_argument("--realizations", type=int, default=20)
    p.add_argument("--replicates", type=int, help="default: 10 spectral, 12 synchronization")
    p.add_argument("--no-figures", action="store_true")
    p.add_argument("--no-bundle", action="store_true")
    p.set_defaults(func=cmd_experiment_run)

    rain = sub.add_parser("rain", help="unified R.A.I.N. demonstrations")
    nsub = rain.add_subparsers(dest="command", required=True)
    p = nsub.add_parser("slice", help="run the integrated vertical slice")
    p.add_argument("--root", default="atlas-data/rain-slice")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--model", choices=("linear", "damped"), default=None)
    p.add_argument("--max-experiments", type=int, default=6)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_rain_slice)
    p = nsub.add_parser("central", help="run the central scientific experiment")
    p.add_argument("--root", default="atlas-data/rain-central")
    p.add_argument(
        "--protocol",
        choices=("v2", "v1"),
        default="v2",
        help="v2: the falsifiable design (default); v1: reproduce the superseded 2026-11-16 protocol",
    )
    p.add_argument(
        "--programs", type=int, help="programs per regime (v2, default 150) or per arm (v1, default 6)"
    )
    p.add_argument("--missions", type=int, help="missions per program (v2 default 4, v1 default 3)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_rain_central)
    p = nsub.add_parser("consolidation", help="run the exploratory complementary-memory comparison")
    p.add_argument("--root", default="atlas-data/rain-consolidation")
    p.add_argument("--programs", type=int, default=60)
    p.add_argument("--seed", type=int, default=20261223)
    p.set_defaults(func=cmd_rain_consolidation)

    research = sub.add_parser(
        "research", help="autonomous, evidence-driven research within an approved charter"
    )
    rsub = research.add_subparsers(dest="command", required=True)
    p = rsub.add_parser("init", help="write the default research charter for review")
    p.add_argument("--root", default="atlas-data/research")
    p.add_argument("--problems", type=int, help="held-out benchmark problems per family (default 50)")
    p.add_argument("--ollama-model", help="allow a local Ollama model as advisor (never as evidence)")
    p.add_argument("--ollama-url", default="http://localhost:11434")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_research_init)
    p = rsub.add_parser("approve", help="record the operator's approval of the charter")
    p.add_argument("--root", default="atlas-data/research")
    p.add_argument("--charter", help="charter file (default ROOT/charter.json)")
    p.add_argument("--operator", required=True)
    p.add_argument("--comment")
    p.set_defaults(func=cmd_research_approve)
    for name, helptext in (
        ("run", "run the approved investigation"),
        ("resume", "resume an interrupted or authorized investigation (verified replay)"),
    ):
        p = rsub.add_parser(name, help=helptext)
        p.add_argument("--root", default="atlas-data/research")
        p.add_argument(
            "--problems", type=int, help="override the charter's benchmark size (must match a resume)"
        )
        p.add_argument("--workers", type=int)
        p.add_argument("--json", action="store_true")
        p.set_defaults(func=cmd_research_run)
    p = rsub.add_parser("demo", help="default charter, scripted-proxy approval (labeled), full investigation")
    p.add_argument("--root", default="atlas-data/research")
    p.add_argument("--problems", type=int, help="held-out benchmark problems per family (default 50)")
    p.add_argument("--workers", type=int)
    p.set_defaults(func=cmd_research_demo)
    p = rsub.add_parser("status", help="missions, verdicts and pending escalations")
    p.add_argument("--root", default="atlas-data/research")
    p.set_defaults(func=cmd_research_status)
    p = rsub.add_parser("authorize", help="answer an escalation request (local operator attestation)")
    p.add_argument("--root", default="atlas-data/research")
    p.add_argument("--request", required=True)
    p.add_argument("--operator", required=True)
    p.add_argument("--experiments", type=int, help="experiments to add (at most the charter's cap)")
    p.add_argument("--deny", action="store_true")
    p.add_argument("--comment")
    p.set_defaults(func=cmd_research_authorize)
    p = rsub.add_parser(
        "benchmark", help="run the benchmark on a split without a ledger (dev split for tuning)"
    )
    p.add_argument("--split", choices=("dev", "held-out"), default="dev")
    p.add_argument("--problems", type=int, default=20)
    p.add_argument("--workers", type=int)
    p.add_argument("--root", help="directory for resumable results")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_research_benchmark)

    claims = sub.add_parser(
        "claims", help="recheck other repositories' published claims against their own evidence"
    )
    csub = claims.add_subparsers(dest="command", required=True)
    p = csub.add_parser("verify", help="check every repository in a portfolio manifest at its pinned commit")
    p.add_argument("--manifest", default="portfolio/manifest.json")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument("--checkouts", help="directory holding existing clones, one per repository name")
    where.add_argument("--fetch", help="cache directory; ATLAS shallow-fetches each pinned commit into it")
    p.add_argument("--heads", action="store_true", help="check current default branches, not the pins")
    p.add_argument("--out", help="where LEDGER.md and ledger.json live (default: beside the manifest)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="write LEDGER.md and ledger.json")
    mode.add_argument("--check", action="store_true", help="fail if the committed ledger differs")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_claims_verify)

    ledger = sub.add_parser("ledger", help="inspect and verify evidence ledgers")
    lsub = ledger.add_subparsers(dest="command", required=True)
    p = lsub.add_parser("search", help="search a verified ledger through a disposable local index")
    p.add_argument("path")
    p.add_argument("query")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_ledger_search)
    p = lsub.add_parser("recover", help="recover a torn final append into a fresh ledger")
    p.add_argument("path")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_recover)
    p = lsub.add_parser("verify", help="recompute the hash chain, object hashes and record rules")
    p.add_argument("path")
    p.set_defaults(func=cmd_ledger_verify)
    p = lsub.add_parser("show", help="list records")
    p.add_argument("path")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--full", action="store_true")
    p.set_defaults(func=cmd_ledger_show)

    firmware = sub.add_parser(
        "firmware",
        help="BLACK GLASS: offline, read-only firmware static analysis (operator-supplied images only)",
    )
    fsub = firmware.add_subparsers(dest="command", required=True)

    p = fsub.add_parser("analyze", help="analyse an image into a fresh ledger + observatory")
    p.add_argument("source", help="firmware archive (tar/zip) or an extracted root-filesystem directory")
    p.add_argument("--root", required=True, help="new output directory; refuses an existing ledger")
    p.add_argument("--label", help="human label for the image")
    p.add_argument(
        "--native-snapshot",
        action="append",
        default=[],
        help="offline Ghidra/IDA call-graph JSON bound to an ELF SHA256 (repeatable)",
    )
    p.add_argument("--manifest", help="expected-digest baseline (JSON) for integrity verification")
    p.add_argument("--signature", help="detached signature file over --signed-target")
    p.add_argument("--public-key", help="operator trust anchor (raw/hex/PEM public key)")
    p.add_argument("--signed-target", help="file the signature covers (default: the source archive)")
    p.add_argument("--algorithm", default="ed25519", help="ed25519 (default), rsa-pss or ecdsa")
    p.set_defaults(func=cmd_firmware_analyze)

    p = fsub.add_parser("inventory", help="print the component inventory (no ledger)")
    p.add_argument("source")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_firmware_inventory)

    p = fsub.add_parser("unpack", help="extract a selected nested tar/zip payload into a fresh directory")
    p.add_argument("source", help="outer archive or extracted firmware directory")
    p.add_argument("--member", required=True, help="relative path to a supported inner archive")
    p.add_argument("--out", required=True, help="new destination for root/ and provenance.json")
    p.set_defaults(func=cmd_firmware_unpack)

    p = fsub.add_parser("diff", help="report noteworthy changes between two images")
    p.add_argument("base")
    p.add_argument("target")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_firmware_diff)

    p = fsub.add_parser("verify", help="verify integrity and/or a signature against trust anchors")
    p.add_argument("source")
    p.add_argument("--manifest")
    p.add_argument("--signature")
    p.add_argument("--public-key")
    p.add_argument("--signed-target")
    p.add_argument("--algorithm", default="ed25519")
    p.set_defaults(func=cmd_firmware_verify)

    p = fsub.add_parser("report", help="render Markdown from a stored analysis.json")
    p.add_argument("analysis")
    p.set_defaults(func=cmd_firmware_report)

    p = fsub.add_parser("inspect", help="read-only query over a stored analysis.json")
    p.add_argument("analysis")
    p.add_argument("query", help="components | services | network | findings | counts | image")
    p.add_argument("--kind")
    p.add_argument("--min-confidence")
    p.add_argument("--max-confidence")
    p.set_defaults(func=cmd_firmware_inspect)

    p = fsub.add_parser("routines", help="explore a native reconstruction.json (functions and derived facts)")
    p.add_argument(
        "reconstruction", help="a blackglass.native-reconstruction/v1 JSON from the Ghidra exporter"
    )
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_firmware_routines)

    p = fsub.add_parser(
        "reconstruct",
        help="validate the clean-room behaviour models against their vectors and binary evidence",
    )
    p.add_argument("routine", nargs="*", help="routine names (default: all committed reconstructions)")
    p.add_argument("--data", help="directory of committed observation facts (default: the package data)")
    p.add_argument("--root", help="also record the reconstruction into a fresh ledger at this root")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_firmware_reconstruct)

    p = fsub.add_parser("evolution", help="routine-level change between two reconstruction.json documents")
    p.add_argument("base")
    p.add_argument("target")
    p.set_defaults(func=cmd_firmware_evolution)

    p = sub.add_parser("env", help="describe the environment and isolation in use")
    p.set_defaults(func=cmd_env)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except Exception as exc:  # noqa: BLE001 - report cleanly, keep a non-zero exit
        from .exec.policy import PolicyRefused  # noqa: PLC0415
        from .ledger.store import LedgerError  # noqa: PLC0415
        from .skills.registry import RegistryError  # noqa: PLC0415

        if isinstance(exc, (RegistryError, LedgerError, PolicyRefused, OSError, ValueError, RuntimeError)):
            print(f"error: {exc}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
