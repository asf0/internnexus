from __future__ import annotations

from pipeline.stages.ingest.sources import registry


def test_ashby_slugs_do_not_include_generic_common_company_slugs(monkeypatch):
    monkeypatch.setattr(
        registry,
        "load_roster",
        lambda: {"greenhouse": [], "lever": [], "ashby": ["notion"]},
    )
    monkeypatch.setattr(registry, "load_common_companies", lambda: ["meta", "microsoft", "netflix"])

    slugs = registry.get_ashby_slugs()

    assert "notion" in slugs
    assert "meta" not in slugs
    assert "microsoft" not in slugs
    assert "netflix" not in slugs


def test_greenhouse_and_lever_still_include_common_company_slugs(monkeypatch):
    monkeypatch.setattr(
        registry,
        "load_roster",
        lambda: {"greenhouse": ["databricks"], "lever": ["stripe"], "ashby": []},
    )
    monkeypatch.setattr(registry, "load_common_companies", lambda: ["meta"])

    assert registry.get_greenhouse_slugs() == ["databricks", "meta"]
    assert registry.get_lever_slugs() == ["meta", "stripe"]


def test_lever_eu_slugs_come_from_their_own_roster_key(monkeypatch):
    monkeypatch.setattr(
        registry,
        "load_roster",
        lambda: {"greenhouse": [], "lever": ["stripe"], "lever_eu": ["aavelabs", "Abzena"], "ashby": []},
    )
    monkeypatch.setattr(registry, "load_common_companies", lambda: [])

    assert registry.get_lever_eu_slugs() == ["Abzena", "aavelabs"]
    assert "aavelabs" not in registry.get_lever_slugs()


def test_lever_eu_entry_wins_over_curated_and_common_us_slugs(monkeypatch):
    monkeypatch.setattr(
        registry,
        "load_roster",
        lambda: {"greenhouse": [], "lever": ["Stripe", "plaid"], "lever_eu": ["stripe", "canva"], "ashby": []},
    )
    monkeypatch.setattr(registry, "load_common_companies", lambda: ["canva", "meta"])

    assert registry.get_lever_eu_slugs() == ["canva", "stripe"]
    assert registry.get_lever_slugs() == ["meta", "plaid"]


def test_lever_eu_slugs_collapse_case_variants(monkeypatch):
    monkeypatch.setattr(registry, "load_roster", lambda: {"lever_eu": ["Abzena", "abzena"]})

    assert registry.get_lever_eu_slugs() == ["Abzena"]


def test_lever_eu_slugs_empty_when_roster_has_no_eu_key(monkeypatch):
    monkeypatch.setattr(registry, "load_roster", lambda: {"greenhouse": [], "lever": ["stripe"], "ashby": []})
    monkeypatch.setattr(registry, "load_common_companies", lambda: [])

    assert registry.get_lever_eu_slugs() == []


def test_roster_slugs_read_only_their_key_and_collapse_case(monkeypatch):
    monkeypatch.setattr(
        registry,
        "load_roster",
        lambda: {"workable": ["Acme", "acme", " beta ", "", 7], "greenhouse": ["other"]},
    )
    monkeypatch.setattr(registry, "load_common_companies", lambda: ["meta"])

    assert registry.get_roster_slugs("workable") == ["Acme", "beta"]
    assert registry.get_roster_slugs("rippling") == []
