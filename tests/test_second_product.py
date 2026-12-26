"""Step 1 tests: second product `spec-clinic` added through registry/products/spec-clinic.yaml alone (fake models only)."""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from crew import Models, office, use
from gatehouse import registry
from gatehouse.config import REGISTRY_DIR


def test_spec_clinic_registry_entry_is_valid_and_approved():
    found = registry.load(REGISTRY_DIR)
    assert found.problems == []

    product = found.get("product", "spec-clinic")
    assert product is not None
    assert product["status"] == "live"
    assert product["live_commit"] == "e4a03cdc4bacecc47947cda8258b25acf82d9146"

    offer = found.get("offer", "spec-clinic")
    assert offer is not None and offer["approved"]["role"] == "owner"

    price = found.get("price", "spec_clinic")
    assert price is not None
    assert price["product"] == "spec-clinic"
    assert price["cents"] == 12000
    assert price["approved"]["role"] == "owner"

    for claim in product["claims"]:
        assert claim["evidence"], f"claim {claim['id']} must name at least one evidence file"
        assert claim["commit"] == product["live_commit"]


async def test_price_question_about_spec_clinic_gets_its_own_price_with_fake_model(tmp_path):
    models = Models(
        conversation=[
            use(
                "reply",
                text="Hello {{person.name}}, a spec clinic costs {{price.spec_clinic}}. {{business}}",
                claims=[],
            )
        ]
    )
    market = await office(tmp_path / "price", models)
    try:
        event = await market.hears("hanna", "What does your spec clinic cost?")
        assert market.handled(event)
        assert len(market.sent()) == 1
        sent_text = market.sent()[0]
        assert "$120" in sent_text
        assert "$300" not in sent_text
        assert "{{price.spec_clinic}}" in market.models.seen("conversation")
    finally:
        await market.close()


async def test_spec_clinic_claim_without_evidence_is_refused_with_fake_model(tmp_path):
    # 1. Unknown claim on live registry is refused and never sent
    unknown_models = Models(
        conversation=[
            [
                use(
                    "reply",
                    text="Hello {{person.name}}, our spec clinic finishes in 90 minutes. {{business}}",
                    claims=["unbacked-spec-claim"],
                )
            ],
            [
                use(
                    "reply",
                    text="Hello {{person.name}}, {{limit_spec_clinic_turnaround}} {{business}}",
                    claims=[],
                )
            ],
        ]
    )
    market = await office(tmp_path / "unknown", unknown_models)
    try:
        event = await market.hears("hanna", "How fast is the spec clinic?")
        assert market.handled(event)
        told = market.models.told("conversation")
        assert any("unbacked-spec-claim" in line and "not in a live product entry" in line for line in told)
        assert len(market.sent()) == 1
        assert "90 minutes" not in market.sent()[0]
        assert "no recorded turnaround time" in market.sent()[0]
    finally:
        await market.close()

    # 2. A spec-clinic claim loaded with empty evidence list is refused by code before sending
    reg_copy = Path(shutil.copytree(REGISTRY_DIR, tmp_path / "registry"))
    clinic_path = reg_copy / "products" / "spec-clinic.yaml"
    data = yaml.safe_load(clinic_path.read_text(encoding="utf-8"))
    data["claims"].append(
        {
            "id": "no-file-claim",
            "text": "Every spec clinic prevents build failures.",
            "evidence": [],
            "commit": data["live_commit"],
            "date": "2026-12-26",
        }
    )
    clinic_path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    files = registry.load(reg_copy)
    assert files.problems == []

    no_ev_models = Models(
        conversation=[
            [
                use(
                    "reply",
                    text="Hello {{person.name}}, every spec clinic prevents build failures. {{business}}",
                    claims=["no-file-claim"],
                )
            ],
            [
                use(
                    "reply",
                    text="Hello {{person.name}}, {{no_evidence}} {{business}}",
                    claims=[],
                )
            ],
        ]
    )
    market2 = await office(tmp_path / "noev", no_ev_models, files=files)
    try:
        event = await market2.hears("hanna", "Does a spec clinic prevent build failures?")
        assert market2.handled(event)
        told = market2.models.told("conversation")
        assert any("no-file-claim" in line and "has no evidence" in line for line in told)
        assert len(market2.sent()) == 1
        assert "prevents build failures" not in market2.sent()[0]
        assert "no evidence" in market2.sent()[0].lower()
    finally:
        await market2.close()
