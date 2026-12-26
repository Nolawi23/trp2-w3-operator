"""Plays the cases of the big run (`evals/big_run`) with the version that made the faults and with the one that stands here, and writes one report.

Usage:
  python evals/old_and_new.py --out evals/results/big-run-cases-fake-hard.json --models fake-hard
  python evals/old_and_new.py --out evals/results/big-run-cases-real.json --models openrouter --max-calls 160 --max-usd 0.20
  python evals/old_and_new.py --old 192633e --only br-7 br-8 br-9 br-10 br-11 br-12 br-13 br-14 --out evals/results/big-run-b-cases-fake.json

The old version is taken from git, only its `src` and `registry`. The cases, the checks, the caps and the office are the same for both, so every
difference comes from the agents, their records and the code around them. Each round plays the old version and then the new one, so that a cap which ends
it early has cost both about the same. The same command goes on where it stopped, and its caps count over all parts.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for folder in (HERE, ROOT / "market"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import big_run_model  # noqa: E402
import desk as market_desk  # noqa: E402
import run_cases  # noqa: E402

import gatehouse  # noqa: E402
from gatehouse.config import SPEND_FILE, STATE_DIR, ConfigError  # noqa: E402

CASES = HERE / "big_run"
OLD = "50a7223"  # the version of the first big run. The cases from br-7 on come from the second one, with 192633e
KEPT = ("case", "round", "status", "reason", "calls_count", "tokens_in", "tokens_out", "paid_cents", "list_cents", "seconds", "text", "waits", "steps")  # of one play, for the report


def _git(*args: str) -> bytes:
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=False)
    if done.returncode:
        raise ConfigError(f"git {args[0]} says: {done.stderr.decode().strip()[:200]}. The old version comes from the history of this repository")
    return done.stdout


def export(commit: str, to: Path) -> Path:
    """The program and the records of an older version, without its evals."""
    with tarfile.open(fileobj=io.BytesIO(_git("archive", "--format=tar", commit, "src", "registry"))) as packed:
        packed.extractall(to, filter="data")
    return to


# --- one round with one version, in a process of its own ---


def _open_desk(models: str, work: Path, calls: int, usd: float) -> market_desk.Desk:
    if models in big_run_model.MODELS:
        caps = market_desk.Caps(work / "caps.db", calls, usd)
        return market_desk.Desk({"gemini": big_run_model.MODELS[models]()}, market_desk.CappedSpend(work / "fake-spend.db", 0, time.time, caps), caps, pause=False)
    return market_desk.open_desk(models, work, calls=calls, usd=usd)


async def _round(spec: dict) -> None:
    program = Path(gatehouse.__file__).resolve()
    if not program.is_relative_to(Path(spec["tree"]).resolve()):
        raise SystemExit(f"this would play {program}, and not the version in {spec['tree']}")
    market_desk.SPEND_FILE = Path(spec["spend"])  # one book for real money, whichever version is played
    desk = _open_desk(spec["models"], Path(spec["work"]), spec["calls"], spec["usd"])
    await run_cases.run_suite(spec["label"], 1, *spec["cases"], cases_dir=CASES, out_path=Path(spec["report"]), desk_factory=desk.another, at_once=spec["at_once"], fake_models=spec["models"] in big_run_model.MODELS, quiet=True)


def _play(tree: Path, spec: dict) -> dict:
    env = {**os.environ, "PYTHONPATH": str(tree / "src")}
    done = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--round", json.dumps({**spec, "tree": str(tree)})], env=env, cwd=ROOT, capture_output=True, text=True, check=False)
    if done.returncode:
        raise ConfigError(f"{spec['label']} did not end well: {(done.stderr or done.stdout).strip()[-600:]}")
    return json.loads(Path(spec["report"]).read_text(encoding="utf-8"))


# --- all of it ---


def compare(out: Path, *, rounds: int = 3, models: str = "fake", only: tuple[str, ...] = (), calls: int = 2000, usd: float = 0.0, at_once: int = 2, old: str = OLD, work: Path | None = None) -> dict:
    cases = [path.stem for path in run_cases.list_cases(CASES, only)]
    if not cases or rounds < 1:
        raise ValueError("there is nothing to play")
    if models in ("openrouter", "all") and usd <= 0:
        raise ValueError(f"--models {models} costs real money, so --max-usd has to say how much")
    work = work or STATE_DIR / "evals" / out.stem
    work.mkdir(parents=True, exist_ok=True)
    here = _git("rev-parse", "--short", "HEAD").decode().strip() + ("+changes" if _git("status", "--porcelain", "--", "src", "registry", "evals/big_run", "evals/run_cases.py", "evals/office.py").strip() else "")
    begun, stopped = datetime.now(UTC).isoformat(timespec="seconds"), None
    plays: dict[str, list[dict]] = {"old": [], "new": []}
    agents: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="gatehouse-old-") as folder:
        trees = {"old": (old, export(old, Path(folder))), "new": (here, ROOT)}
        for n in range(rounds):
            for version, (commit, tree) in trees.items():
                if stopped:
                    break
                report = work / f"r{n}-{version}-{commit}.json"
                known = json.loads(report.read_text(encoding="utf-8")) if report.is_file() and "+" not in commit else None
                if known and not known["stopped"] and {run["case"] for run in known["runs"]} == set(cases):
                    played = known  # an earlier part of the same command has paid for it
                else:
                    label = f"{version}-r{n}"
                    played = _play(tree, {"label": label, "report": str(report), "models": models, "work": str(work), "calls": calls, "usd": usd, "at_once": at_once, "cases": cases, "spend": str(SPEND_FILE)})
                stopped = played["stopped"]
                agents[version] = {agent: _version(tree, agent) for agent in played["agents"]}
                plays[version] += [{**run, "round": n} for run in played["runs"]]
    caps = market_desk.Caps(work / "caps.db", calls, usd)
    result = {
        "schema": "gatehouse.old_and_new.v1", "models": models, "fake_models": models in big_run_model.MODELS, "rounds": rounds, "started_at": begun, "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "max_calls": calls, "max_usd": usd, "calls": caps.calls, "paid_usd": round(caps.usd, 6), "stopped": stopped,
        "versions": {version: {"commit": commit, "agents": agents.get(version, {}), **_counted(plays[version], cases)} for version, commit in (("old", old), ("new", here))},
        "runs": [{"version": version, **{name: run[name] for name in KEPT}} for version, runs in plays.items() for run in sorted(runs, key=lambda run: (run["case"], run["round"]))],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return result


def _version(tree: Path, agent: str) -> int:
    return run_cases.yaml.safe_load((tree / "registry" / "agents" / f"{agent}.yaml").read_text(encoding="utf-8"))["version"]


def _counted(runs: list[dict], cases: list[str]) -> dict:
    of = {case: [run for run in runs if run["case"] == case] for case in cases}
    return {
        "right": sum(run["status"] == "right" for run in runs), "wrong": sum(run["status"] == "wrong" for run in runs), "no_answer": sum(run["status"] == "no_answer" for run in runs), "runs": len(runs),
        "calls": sum(run["calls_count"] for run in runs), "paid_usd": round(sum(run["paid_cents"] for run in runs) / 100, 6),
        "cases": {case: f"{sum(run['status'] == 'right' for run in played)}/{len(played)}" for case, played in of.items()},
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Play the cases of the big run with the old and the new version.")
    parser.add_argument("--out", type=Path, help="File for the report.")
    parser.add_argument("--rounds", type=int, default=3, help="How often each case is played with each version.")
    parser.add_argument("--models", choices=tuple(market_desk.MODELS), default="fake", help="'fake' does its work well, 'fake-hard' makes the mistakes of the big run, both cost nothing. 'gemini' and 'free' cost nothing either, 'openrouter' and 'all' cost real money.")
    parser.add_argument("--only", nargs="+", default=(), help="Only cases that begin like this.")
    parser.add_argument("--old", default=OLD, help=f"The old version, a commit of this repository. Without it {OLD}. The cases from br-7 on belong to 192633e.")
    parser.add_argument("--max-calls", type=int, default=2000, help="Most questions to models, both versions together.")
    parser.add_argument("--max-usd", type=float, default=0.0, help="Most real money in dollars, both versions together.")
    parser.add_argument("--at-once", type=int, default=2, help="How many cases at the same time.")
    parser.add_argument("--round", dest="spec", help=argparse.SUPPRESS)  # for the process of one round
    args = parser.parse_args(argv)
    if not args.spec and not args.out:
        parser.error("--out is needed")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.spec:
        asyncio.run(_round(json.loads(args.spec)))
        return 0
    try:
        result = compare(args.out, rounds=args.rounds, models=args.models, only=tuple(args.only), calls=args.max_calls, usd=args.max_usd, at_once=args.at_once, old=args.old)
    except (ValueError, ConfigError) as wrong:
        print(f"not possible: {wrong}", file=sys.stderr)
        return 2
    old, new = result["versions"]["old"], result["versions"]["new"]
    print(f"{'case':44} old {old['commit']:9} new {new['commit']}")
    for case in old["cases"]:
        print(f"{case:44} {old['cases'][case]:13} {new['cases'][case]}")
    print(f"{'all':44} {old['right']}/{old['runs']:<11} {new['right']}/{new['runs']}")
    print(f"models: {result['models']}, calls: {result['calls']} of {result['max_calls']}, paid: ${result['paid_usd']:.4f} of ${result['max_usd']:.2f}, written to {args.out}")
    if result["stopped"]:
        print(f"NOT COMPLETE: {result['stopped']}. A case that was cut off is not counted. The same command goes on, but only with a higher cap.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
