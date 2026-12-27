from __future__ import annotations

from pipeline.tests.paths import PROJECT_ROOT
import sys
from pathlib import Path

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pipeline.stages.classification import get_canonical_category


def test_professional_services_engineer_maps_to_software_engineering():
    assert get_canonical_category("professional_services_engineer") == "software_engineering"


def test_shipping_maps_to_operations():
    assert get_canonical_category("shipping") == "operations"
    assert get_canonical_category("shipping_operations") == "operations"


def test_payroll_associate_maps_to_finance():
    assert get_canonical_category("payroll_associate") == "finance"
    assert get_canonical_category("payroll") == "finance"
    assert get_canonical_category("payroll_specialist") == "finance"


def test_none_stays_invalid():
    assert get_canonical_category("none") is None
    assert get_canonical_category("None") is None


def test_new_canonical_categories_map_correctly():
    assert get_canonical_category("accountant") == "accounting"
    assert get_canonical_category("compliance_analyst") == "compliance"
    assert get_canonical_category("risk_analysis") == "risk_management"
    assert get_canonical_category("talent_sourcing") == "recruiting"
    assert get_canonical_category("application_support") == "customer_support"
    assert get_canonical_category("supply_chain_specialist") == "logistics_supply_chain"


def test_data_backed_occupational_categories_map_correctly():
    assert get_canonical_category("executive_assistant") == "administrative"
    assert get_canonical_category("claims_adjuster") == "insurance"
    assert get_canonical_category("news_producer") == "media_production"
    assert get_canonical_category("video_production") == "media_production"
    assert get_canonical_category("restaurant_management") == "hospitality"
    assert get_canonical_category("property_management") == "real_estate"


def test_latest_single_job_rejection_aliases_map_to_existing_categories():
    assert get_canonical_category("support") == "customer_support"
    assert get_canonical_category("telecommunications") == "hardware_engineering"
    assert get_canonical_category("manufacturing") == "hardware_engineering"
    assert get_canonical_category("revenue_operations") == "operations"


def test_latest_pipeline_rejection_aliases_map_to_existing_categories():
    assert get_canonical_category("agriculture") == "operations"
    assert get_canonical_category("automotive") == "skilled_trades"
    assert get_canonical_category("community_service") == "operations"
    assert get_canonical_category("human_engineering") == "hr"
    assert get_canonical_category("people_ops") == "hr"
    assert get_canonical_category("retail") == "retail"
    assert get_canonical_category("sports") == "operations"
    assert get_canonical_category("surveying") == "construction"


def test_unmapped_values_now_resolve_to_null(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert get_canonical_category("totally_new_category_we_have_never_seen") is None


def test_category_mapping_json_targets_valid_canonical_categories():
    import json

    from pipeline.stages.classification.mapping import (
        CANONICAL_CATEGORIES,
        CATEGORY_MAPPING,
        INVALID_CATEGORIES,
        _DATA_PATH,
    )

    data = json.loads(_DATA_PATH.read_text())

    assert data["canonical_categories"] == CANONICAL_CATEGORIES
    assert set(data["invalid_categories"]) == INVALID_CATEGORIES
    assert CATEGORY_MAPPING

    canonical = set(CANONICAL_CATEGORIES)
    invalid_targets = {
        alias: target for alias, target in CATEGORY_MAPPING.items() if target is not None and target not in canonical
    }
    assert invalid_targets == {}


def test_v2_categories_are_canonical():
    for slug in ("skilled_trades", "retail", "ai_data_training"):
        assert get_canonical_category(slug) == slug


def test_v2_aliases_route_to_new_categories():
    assert get_canonical_category("ai_trainer") == "ai_data_training"
    # Without the explicit alias, the "_training" suffix rule would send this to education.
    assert get_canonical_category("ai_training") == "ai_data_training"
    assert get_canonical_category("data_labeling") == "ai_data_training"
    assert get_canonical_category("maintenance_technician") == "skilled_trades"
    assert get_canonical_category("electrician") == "skilled_trades"
    # Without the explicit alias, the "_sales" suffix rule would send this to sales.
    assert get_canonical_category("retail_sales") == "retail"
    assert get_canonical_category("driver") == "logistics_supply_chain"


def test_v2_aliases_route_through_suffix_rules():
    assert get_canonical_category("retail_manager") == "retail"
    assert get_canonical_category("maintenance_manager") == "skilled_trades"
    assert get_canonical_category("ai_data_training_us") == "ai_data_training"


def test_short_v2_aliases_do_not_capture_engineering_slugs():
    # "driver" and "maintenance" are logistics/trades aliases; the suffix rule
    # would otherwise send device-driver and maintenance *engineering* there too.
    assert get_canonical_category("driver_development") == "software_engineering"
    assert get_canonical_category("driver_engineering") == "software_engineering"
    assert get_canonical_category("maintenance_engineering") == "hardware_engineering"
    assert get_canonical_category("field_service_engineering") == "hardware_engineering"


def test_old_aliases_agree_with_v2_definitions():
    assert get_canonical_category("welder") == "skilled_trades"
    assert get_canonical_category("production_workforce") == "skilled_trades"
    assert get_canonical_category("store_operations") == "retail"
    assert get_canonical_category("ai_testing") == "ai_data_training"
    assert get_canonical_category("translation_quality_rater") == "ai_data_training"
    assert get_canonical_category("environmental_health_and_safety") == "operations"


def test_reconciled_aliases_align_with_prompt_taxonomy():
    from pipeline.stages.classification.mapping import CATEGORY_MAPPING

    assert "totally_unknown_category_slug" not in CATEGORY_MAPPING
    assert get_canonical_category("civil_engineering") == "construction"
    assert get_canonical_category("data_entry") == "administrative"
    assert get_canonical_category("data_law") == "legal"
    assert get_canonical_category("data_privacy") == "compliance"
    assert get_canonical_category("graphic_design") == "product_design"
    assert get_canonical_category("graphic_designer") == "product_design"
    assert get_canonical_category("infrastructure_engineer") == "devops"
    assert get_canonical_category("it_support") == "customer_support"
    assert get_canonical_category("technical_support") == "customer_support"
    assert get_canonical_category("technical_support_engineer") == "customer_support"
    assert get_canonical_category("recruitment") == "recruiting"
    assert get_canonical_category("recruitment_coordinator") == "recruiting"
    assert get_canonical_category("recruitment_management") == "recruiting"
    assert get_canonical_category("talent_acquisition") == "recruiting"
    assert get_canonical_category("sales_engineering") == "sales"
    assert get_canonical_category("site_reliability_engineering") == "devops"
    assert get_canonical_category("sre") == "devops"
    assert get_canonical_category("technical_program_management") == "project_management"
    assert get_canonical_category("technical_project_management") == "project_management"


def test_explicit_null_category_mapping_does_not_log_unmapped_or_strip_suffix(tmp_path, monkeypatch):
    from pipeline.stages.classification import mapping

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setitem(mapping.CATEGORY_MAPPING, "finance_operations_excluded", None)

    assert get_canonical_category("test") is None
    assert get_canonical_category("tester") is None
    assert get_canonical_category("finance_operations_excluded") is None
    assert not (tmp_path / "unmapped_categories.json").exists()
