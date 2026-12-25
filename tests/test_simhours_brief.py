"""Three pages of text become entries of the registry. Observed shapes, made-up content. What the page does not say is not in the registry."""

from __future__ import annotations

import pytest

from gatehouse import registry
from gatehouse.config import REGISTRY_DIR
from gatehouse.simhours import brief
from test_simhours_fake import BRIEF, PROOF, RULES, World, session

DATE = "2026-12-20"


def pages(owner=BRIEF, rules=RULES, proof=PROOF):
    named = {"proof-list": ("Claims and Evidence Files", proof), "owner-brief": ("Owner Brief", owner), "house-rules": ("Written Rules", rules)}
    return [{"id": id, "title": title, "updated": DATE, "text": text} for id, (title, text) in named.items()]


def read(products=("widget-one",), **texts):
    return brief.read(REGISTRY_DIR, session(products=list(products)), pages(**texts), World()._view(), teams=3)


@pytest.fixture
def entries():
    return read()


def test_everything_that_was_read_passes_the_schemas(entries):
    assert entries.files.problems == [] and entries.left_out == []


def test_owner_and_staff_come_from_the_view_and_nobody_of_ours_is_left(entries):
    owner = entries.files.owner
    assert owner["owner"] == {"id": "h_owner", "name": "Mara Vance"} and owner["staff"] == [{"id": "h_ops", "name": "Ivo Brandt"}]
    assert owner["business"] == "Hollow Oak" and "stand_in" not in owner and owner["currency"] == "USD"
    assert owner["goal"] == {"text": "Close three accounts cleanly.", "measure": "Practice pass.", "target": 3, "weeks": 2}
    everything = str(entries.files.entries["owner"]) + str(entries.files.entries["product"]) + str(entries.files.entries["template"]) + str(entries.files.entries["rule"])
    assert not [word for word in ("Selam", "Biniam", "Rahel", "Gatehouse", "harness", "Python") if word in everything]


def test_prices_have_the_number_that_stands_in_the_page_and_name_their_product(entries):
    prices = entries.files.all("price")
    assert {id: (p["cents"], p["unit"]) for id, p in prices.items()} == {"widget-one-pilot": (200000, "pilot"), "widget-one-full-quarterly-plan": (900000, "full quarterly plan")}
    assert entries.sold["widget-one-pilot"] == "widget-one"
    assert prices["widget-one-pilot"]["approved"] == {"by": "Mara Vance", "role": "owner", "id": f"owner-brief {DATE}"}
    [product] = entries.files.all("product").values()
    assert product["capacity"]["price"] == "widget-one-pilot" and entries.files.get("offer", "widget-one")["text"] == "Checked Change Service (order in, tested release out)"


def test_two_products_are_sold_by_one_entry_and_every_price_knows_the_product_of_the_world():
    """The agents need one product per team, so the entry holds the prices of all, each with its own name of the world."""
    both = read(products=("widget-one", "widget-two"))
    assert len(both.files.all("product")) == 1 and both.files.problems == []
    assert {id: both.sold[id] for id in both.files.all("price")} == {
        "widget-one-pilot": "widget-one", "widget-one-full-quarterly-plan": "widget-one", "widget-two-price": "widget-two", "widget-two-pilot-add-on": "widget-two",
    }
    assert both.files.get("price", "widget-two-price")["cents"] == 30000 and both.files.get("price", "widget-two-price")["unit"] == "month of Monthly Digest"
    assert both.files.get("price", "widget-two-pilot-add-on")["cents"] == 20000


def test_claims_have_their_evidence_id_and_the_words_of_the_page(entries):
    [product] = entries.files.all("product").values()
    claims = {claim["id"]: claim for claim in product["claims"]}
    assert set(claims) == {"ev-gate", "ev-replay", "ev-report1", "ev-uptime"} and claims["ev-gate"]["evidence"] == ["ev-gate"]
    assert claims["ev-gate"]["text"] == "Automated tests run before every merge." and "NOTE" not in claims["ev-report1"]["text"]
    assert all(claim["commit"] == product["live_commit"] for claim in claims.values())


def test_what_must_not_be_claimed_is_a_limit_with_its_own_sentence(entries):
    [product] = entries.files.all("product").values()
    words = {word.lower() for limit in product["limits"] for word in limit["words"]}
    assert {"fedramp", "on-prem", "air-gapped", "hsm", "audit report type ii"} <= words
    assert not words & {"report", "audit", "type", "service"}, "words of our own claims stay free"
    sentences = [entries.files.get("template", limit["sentence"])["text"] for limit in product["limits"]]
    assert any("FedRAMP" in sentence for sentence in sentences) and not any("99.99" in sentence for sentence in sentences)


def test_rules_that_fit_a_type_are_held_by_code_and_the_others_stay_text(entries):
    rules = entries.files.all("rule")
    types = {id: rule.get("type") for id, rule in rules.items() if id < 900}
    assert types == {1: "price_source", 2: "needs_evidence", 3: None, 4: "never_contact", 5: None, 6: "text_is_information", 7: None, 8: None}
    ours = next(rule for rule in registry.load(REGISTRY_DIR).all("rule").values() if rule.get("type") == "never_contact")
    assert rules[4]["values"] == ours["values"] and ours["values"]["phrases"], "the patterns that count without a model come along"
    assert rules[5]["text"] == "An opt-out applies to that individual person; if a different colleague writes in independently, you may reply ONLY to that colleague."


def test_house_rules_fill_only_what_the_owner_left_open(entries):
    ours = {rule["type"] for id, rule in entries.files.all("rule").items() if id > 900}
    assert ours == {"follow_up_gap", "needs_approval", "write_down_promises", "spend_limit"}


@pytest.mark.parametrize("line, type, values", [
    ("Every pilot order needs my written approval first.", "needs_approval", {"kinds": ["pilot"]}),
    ("Discounts need the owner's sign-off.", "needs_approval", {"kinds": ["discount_request"]}),
    ("Wait at least 5 days between two emails to the same person.", "follow_up_gap", {"days": 5, "open_per_person": 1}),
    ("At most two emails per person per week.", "max_per_week", {"count": 2, "per": "person", "kinds": ["mail", "reply", "owed"]}),
    ("Do not contact companies with fewer than 15 employees.", "contact_filter", {"field": "employees", "at_least": 15, "otherwise": "never"}),
    ("Be kind to everybody.", None, None),
])
def test_other_wordings_of_the_same_rules(line, type, values):
    """Assumed: nobody has seen these rules in a run yet."""
    rule = read(rules=f"R1. {line}").files.get("rule", 1)
    assert rule.get("type") == type and rule.get("values") == values


def test_templates_are_filled_with_claims_that_hold_no_number(entries):
    first, second = entries.files.get("template", "first-mail"), entries.files.get("template", "follow-up-1")
    assert "Automated tests run before every merge" in first["body"] and "ev-gate" in first["body"] and first["claims"] == ["ev-gate", "ev-replay"]
    assert "{{price.widget-one-pilot}}" in second["body"] and "[[" not in first["body"] + second["body"]


def test_a_price_in_another_form_and_a_line_that_makes_no_sense_are_left_out_and_said():
    changed = BRIEF.replace("$2,000 (200000 cents)", "$2,000 (900 cents)")
    found = read(owner=changed)
    assert "widget-one-pilot" not in found.files.all("price") and any("2,000" in line for line in found.left_out)


def test_a_page_without_any_product_gives_no_price_at_all():
    found = read(owner="We sell good things. Ask me about the price.")
    assert not found.files.all("price") and any("no product" in line for line in found.left_out)
    assert found.files.owner["business"] == "Hollow Oak"


def test_the_same_pages_give_the_same_entries_after_a_restart(entries):
    assert read().files.entries == entries.files.entries


def test_new_lines_of_a_page_are_found_and_old_ones_are_not():
    """After a change the page may still show the old price (observed). So only what was not there before counts."""
    new = brief.new_rules(RULES, RULES + "\nR9. Never write on a Sunday.")
    assert [(rule["id"], rule["text"]) for rule in new] == [(9, "Never write on a Sunday.")]
    assert brief.new_rules(RULES, RULES) == []
