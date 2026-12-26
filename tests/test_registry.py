"""B1: the registry files, their loader, the two documents and the evidence check."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR, REPO_ROOT


@pytest.fixture
def files(tmp_path):
    """A copy of the registry that a test may break."""
    return Path(shutil.copytree(REGISTRY_DIR, tmp_path / "registry"))


def edit(path: Path, change):
    """Load a YAML file, change the data, write it back."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def test_the_real_registry_loads_without_a_problem():
    found = registry.load(REGISTRY_DIR)
    assert found.problems == []
    assert sorted(found.all("rule")) == list(range(1, 13))
    assert sorted(found.all("agent")) == ["conversation", "lead", "outreach", "pilot", "research", "reviewer"]
    mails = {t["step"]: t["id"] for t in found.all("template").values() if t["kind"] == "mail" and t["product"] == "delivery-harness"}
    assert mails == {1: "first-mail", 2: "follow-up-1", 3: "follow-up-2"}
    assert found.get("rule", 2)["values"]["days"] == 3
    assert found.get("product", "delivery-harness")["live_commit"] == "e4a03cdc4bacecc47947cda8258b25acf82d9146"


WAITS_FOR_THE_OWNER = {"spec-clinic-first-mail"}  # a text that the owner has not approved. Every mail with it waits for a yes. Take it out when it is approved


def test_every_starting_entry_is_approved_by_the_owner():
    found = registry.load(REGISTRY_DIR)
    for kind in ("rule", "price", "offer", "template"):
        for id, entry in found.all(kind).items():
            if id in WAITS_FOR_THE_OWNER:
                assert "approved" not in entry, f"{id} is approved now"
                continue
            assert entry.get("approved", {}).get("role") == "owner", f"{kind} {id}"
            assert entry["approved"]["id"], f"{kind} {id}"


def test_the_texts_say_no_more_than_the_evidence_shows():
    """A change that only touches settings goes live without the examiner, and the fallback helps only when a build fails its tests."""
    found = registry.load(REGISTRY_DIR)
    product, templates = found.get("product", "delivery-harness"), found.all("template")
    bodies = {id: " ".join(t["body"].split()) for id, t in templates.items() if t["kind"] == "mail"}
    assert "A separate examiner tests each new build before it goes live. If a build fails its tests, a safe fallback answers instead." in bodies["first-mail"]
    assert "A build that fails its tests does not go live." in bodies["follow-up-1"]
    assert "{{limit_releases}} {{limit_changes}}" in bodies["follow-up-2"]
    said = " ".join([*bodies.values(), found.get("offer", "delivery-harness")["text"], product["delivers"], *(c["text"] for c in product["claims"])])
    for too_much in ("checked change", "a build fails,", "that fails does not", "for each build", "tests each build"):
        assert too_much not in said, too_much
    [changes] = [limit for limit in product["limits"] if limit["id"] == "changes"]
    assert changes["sentence"] == "limit_changes" and changes["evidence"] == ["DESIGN.md", "RESULTS.md", "src/harness/autonomous_worker.py"]
    assert changes["text"].endswith("In runs 1, 5 and 6 a second version with new code passed only 2 of 11, 1 of 16 and 1 of 15 checks, so it did not go live.")
    assert "without the examiner's tests" in templates["limit_changes"]["text"] and "Its answers then timed out" in templates["limit_releases"]["text"]


BROKEN = {
    "a price that is text": ("products/delivery-harness.yaml", lambda d: d["prices"][0].update(cents="300"), "prices[0].cents", ("price", "per_change")),
    "a price without a unit": ("products/delivery-harness.yaml", lambda d: d["prices"][1].pop("unit"), "prices[1].unit", ("price", "pilot")),
    "a claim with half a commit": ("products/delivery-harness.yaml", lambda d: d["claims"][2].update(commit="e4a03cd"), "claims[2].commit", ("product", "delivery-harness")),
    "a field nobody knows": ("owner/gatehouse.yaml", lambda d: d.update(aproval_mode=True), "aproval_mode", ("owner", "gatehouse")),
    "a tier that does not exist": ("agents/outreach.yaml", lambda d: d["tools"].update(mail="maybe"), "tools.mail", ("agent", "outreach")),
    "an agent without a goal": ("agents/lead.yaml", lambda d: d.pop("goal"), "goal", ("agent", "lead")),
    "a gap of no days": ("rules.yaml", lambda d: d[1]["values"].update(days=0), "values.days", ("rule", 2)),
    "a value its type does not have": ("rules.yaml", lambda d: d[11]["values"].update(euros=5), "values.euros", ("rule", 12)),
    "a type without its values": ("rules.yaml", lambda d: d[8].pop("values"), "values", ("rule", 9)),
    "a price typed into a template": ("templates/first-mail.yaml", lambda d: d.update(body=d["body"].replace("{{price.per_change}}", "$300")), "body", ("template", "first-mail")),
    "a price typed into a sentence": ("templates/sentences.yaml", lambda d: d[0].update(text="We never go under 250 dollars."), "text", ("template", "no_discount")),
    "a placeholder nobody can fill": ("templates/follow-up-1.yaml", lambda d: d.update(body=d["body"] + "{{price.gold}}"), "body", ("template", "follow-up-1")),
    "a slot that is not described": ("templates/follow-up-1.yaml", lambda d: d.update(slots={}), "slots.why_it_matters", ("template", "follow-up-1")),
    "a claim that does not exist": ("templates/first-mail.yaml", lambda d: d["claims"].append("moon-landing"), "claims[2]", ("template", "first-mail")),
}


@pytest.mark.parametrize("name", BROKEN)
def test_a_broken_entry_is_not_loaded_and_the_field_is_named(files, name):
    path, change, field, (kind, id) = BROKEN[name]
    edit(files / path, change)
    found = registry.load(files)
    assert found.get(kind, id) is None, "the broken entry was loaded"
    assert any(path in p and re.search(rf" {re.escape(field)}(?!\w)", p) for p in found.problems), found.problems


def test_one_broken_entry_does_not_take_the_others_with_it(files):
    edit(files / "rules.yaml", lambda d: d[1]["values"].update(days="three"))
    found = registry.load(files)
    assert sorted(found.all("rule")) == [1, *range(3, 13)]
    assert len(found.problems) == 1


def test_a_file_that_is_no_yaml_is_named(files):
    (files / "agents" / "lead.yaml").write_text("id: [lead\n", encoding="utf-8")
    found = registry.load(files)
    assert found.get("agent", "lead") is None and found.get("agent", "research")
    assert any("agents/lead.yaml" in p for p in found.problems)


@pytest.mark.parametrize("body", ["- a\n- b\n", "just words\n", "7\n", "", "base_rules: 5\n"])
@pytest.mark.parametrize("name", ["agents/odd.yaml", "agents/base.yaml", "products/odd.yaml", "templates/odd.yaml", "owner/odd.yaml"])
def test_a_file_that_holds_something_else_is_named_and_stops_nothing(files, name, body):
    (files / name).write_text(body, encoding="utf-8")
    found = registry.load(files)
    assert any(p.startswith(name) for p in found.problems), found.problems
    assert found.owner["id"] == "gatehouse" and found.get("product", "delivery-harness") and found.get("template", "first-mail")
    assert len(found.all("agent")) == (0 if name == "agents/base.yaml" else 6)


def test_agents_without_a_base_record_are_named(files):
    (files / "agents" / "base.yaml").unlink()
    found = registry.load(files)
    assert found.all("agent") == {} and len(found.problems) == 6
    assert any("agents/lead.yaml" in p and "base" in p for p in found.problems)


@pytest.mark.parametrize("shared", ["price", "claim"])
def test_two_products_cannot_share_a_price_or_a_claim(files, shared):
    second = yaml.safe_load((files / "products" / "delivery-harness.yaml").read_text(encoding="utf-8"))
    second["id"] = "second-product"
    for price in second["prices"] if shared == "claim" else ():
        price["id"] = f"second_{price['id']}"
    for claim in second["claims"] if shared == "price" else ():
        claim["id"] = f"second-{claim['id']}"
    second["capacity"]["price"] = second["prices"][1]["id"]
    (files / "products" / "second.yaml").write_text(yaml.safe_dump(second), encoding="utf-8")
    found = registry.load(files)
    assert found.get("product", "second-product") is None and found.get("price", "per_change")["product"] == "delivery-harness"
    assert all(p.startswith("products/second.yaml") for p in found.problems) and found.problems


@pytest.mark.parametrize("rule", ["opt_out", "evidence", "kill_switch"])
def test_a_child_cannot_override_a_base_rule(files, rule):
    edit(files / "agents" / "outreach.yaml", lambda d: d.update(base_rules={rule: "Only if the prospect is small."}))
    found = registry.load(files)
    assert found.get("agent", "outreach") is None, "a child overrode a base rule"
    assert any("agents/outreach.yaml" in p and f"base_rules.{rule}" in p for p in found.problems), found.problems


def test_a_child_changes_only_what_differs():
    base = yaml.safe_load((REGISTRY_DIR / "agents" / "base.yaml").read_text(encoding="utf-8"))
    outreach = registry.load(REGISTRY_DIR).get("agent", "outreach")
    assert outreach["base_rules"] == base["base_rules"]
    assert outreach["instructions"][: len(base["instructions"])] == base["instructions"]
    assert outreach["model"] == {**base["model"], "class": "writer"}
    assert outreach["tools"]["ask"] == "act" and outreach["tools"]["mail"] == "act_and_tell"
    assert set(base["context"]["kept_out"]) <= set(outreach["context"]["kept_out"])


def test_the_loader_takes_an_entry_without_an_approval(files):
    edit(files / "products" / "delivery-harness.yaml", lambda d: d["prices"][0].pop("approved"))
    found = registry.load(files)
    assert found.problems == []
    assert "approved" not in found.get("price", "per_change")


def test_a_rule_without_a_type_loads_and_the_document_says_that_code_does_not_hold_it(files):
    import build_docs

    edit(files / "rules.yaml", lambda d: d.append({"id": 13, "version": 1, "scope": "mail", "owner": "Rahel Mekonnen", "text": "Be kind on Mondays."}))
    found = registry.load(files)
    assert found.problems == [] and 13 in found.all("rule")
    line = next(l for l in build_docs.rules(found).splitlines() if "Be kind on Mondays." in l)
    assert "not enforced by code" in line.lower()


def test_rule_texts_follow_their_values_and_the_owner(files):
    edit(files / "rules.yaml", lambda d: d[1]["values"].update(days=5))
    edit(files / "rules.yaml", lambda d: d[11]["values"].update(cents=250000))
    edit(files / "owner" / "gatehouse.yaml", lambda d: d.update(owner={"id": "dawit", "name": "Dawit Alemu"}))
    found = registry.load(files)
    assert "gap of 5 virtual days" in registry.rule_text(found, 2)
    assert registry.rule_text(found, 12) == "If Dawit Alemu is away, Biniam Haile approves up to $2,500 and no discounts."


def test_the_rules_say_what_code_does_not_hold_yet():
    """A reader must not believe more than is true. Each of these sentences goes when the part is built."""
    rows = {int(line.split("|")[1]): line for line in (REPO_ROOT / "RULES.md").read_text(encoding="utf-8").splitlines() if line[:3].strip("| ").isdigit()}
    not_yet = {
        7: "today a pilot is one order that carries its number of changes. One order per change comes with the delivery adapter.",
    }
    assert len(rows) == 12 and {id for id, line in rows.items() if "**Not held yet:**" in line or "Not enforced by code" in line} == set(not_yet)
    for id, sentence in not_yet.items():
        assert sentence in rows[id], id
    for id, part in ((1, "newer mail"), (2, "any product"), (2, "any campaign"), (2, "same address"), (9, "own people"), (3, "can still miss one"), (6, "It can miss one"), (11, "at list price")):
        assert part in rows[id].split("|")[5], (id, part)


def test_the_documents_match_the_registry():
    import build_docs

    found = registry.load(REGISTRY_DIR)
    for name, text in build_docs.documents(found).items():
        assert (REPO_ROOT / name).read_text(encoding="utf-8") == text, f"{name} is old: run scripts/build_docs.py"


def test_the_offer_document_holds_prices_evidence_limits_and_run_nine():
    import build_docs

    text = build_docs.offer(registry.load(REGISTRY_DIR))
    for part in ("$300", "$900", "separate-examiner", "src/harness/safe_fallback.py", "In run 9 the build passed its tests and went live, then its deliveries timed out", "PHP"):
        assert part in text, part


def test_no_person_price_or_limit_is_written_in_code():
    found = registry.load(REGISTRY_DIR)
    owner = found.get("owner", "gatehouse")
    names = {word for p in (owner["owner"], owner["stand_in"], *owner["staff"]) for word in (p["id"], *p["name"].split())}
    amounts = {str(p["cents"]) for p in found.all("price").values()} | {str(found.get("rule", 12)["values"]["cents"])}
    assert len(names) == 9 and len(amounts) == len(found.all("price")) + 1 and len(amounts) >= 3
    for path in [*(REPO_ROOT / "src").rglob("*.py"), *(REPO_ROOT / "scripts").glob("*.py")]:
        words = set(re.findall(r"[A-Za-z]+|\d+", path.read_text(encoding="utf-8").replace("_", "")))
        assert not (names & {w.lower() for w in words} | names & words | amounts & words), path


# --- scripts/check_evidence.py -------------------------------------------------------------------


@pytest.fixture
def evidence_repo(tmp_path):
    """A small git repository that holds every evidence file of the product, and the commit of it."""
    repo = tmp_path / "evidence"
    found = registry.load(REGISTRY_DIR)
    names = {f for p in found.all("product").values() for part in (*p["claims"], *p["limits"]) for f in part.get("evidence", [])}
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x", encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
        subprocess.run([*git, *command], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    return repo, commit


def check_evidence(files, *options, env=None):
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_evidence.py"), "--registry", str(files), *options],
        capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **(env or {})},
    )


def at_commit(files, commit, extra=()):
    for path in sorted((files / "products").glob("*.yaml")):
        def change(d, is_main=path.name == "delivery-harness.yaml"):
            d["live_commit"] = commit
            for claim in d["claims"]:
                claim["commit"] = commit
            if is_main:
                d["claims"][0]["evidence"].extend(extra)

        edit(path, change)


def test_evidence_files_are_looked_up_at_their_commit(files, evidence_repo):
    repo, commit = evidence_repo
    at_commit(files, commit)
    (repo / "CLAIMS.md").unlink()  # gone from the folder, still there at the commit
    for run in (check_evidence(files, "--repo", str(repo)), check_evidence(files, env={"GATEHOUSE_EVIDENCE_REPO": str(repo)})):
        assert run.returncode == 0, run.stdout + run.stderr
    at_commit(files, commit, extra=["src/not_there.py"])
    run = check_evidence(files, "--repo", str(repo))
    assert run.returncode == 1
    assert "repeat-safe-orders" in run.stdout and "src/not_there.py" in run.stdout


def test_the_evidence_check_needs_a_path_and_has_none_of_its_own(files):
    run = check_evidence(files)
    assert run.returncode == 2 and "--repo" in run.stdout + run.stderr
    source = (REPO_ROOT / "scripts" / "check_evidence.py").read_text(encoding="utf-8")
    assert "WEEK" not in source and "/Users/" not in source
