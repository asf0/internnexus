"""Prompt construction helpers for job classification."""

from __future__ import annotations

import json

from pipeline.stages.classification.mapping import CANONICAL_CATEGORIES

MAX_DESCRIPTION_LENGTH = 500

# One definition per canonical slug. "not:" clauses send look-alike jobs to the
# right slug; they carry most of the accuracy gain over bare keyword hints.
CATEGORY_DEFINITIONS: dict[str, str] = {
    "software_engineering": (
        "writes and ships software (backend, frontend, mobile, full-stack, embedded software, managers of "
        "software teams). not: infrastructure/SRE -> devops; ML models -> machine_learning"
    ),
    "data_science": (
        "analytics, statistics, experimentation, BI and reporting, data analysts. "
        "not: growth/marketing analysts whose output is campaigns -> marketing"
    ),
    "data_engineering": "builds data pipelines, warehouses, ETL; database administration",
    "machine_learning": (
        "builds or trains ML/AI models, ML research engineering, MLOps. "
        "not: freelance AI trainers/raters -> ai_data_training"
    ),
    "product_management": (
        "owns a product's roadmap, requirements and prioritisation (product managers, product owners). "
        "not: product marketing -> marketing; program delivery -> project_management"
    ),
    "product_design": "UX, UI, interaction, visual and industrial design",
    "sales": (
        "sells for quota: account executives, BDR/SDR, account managers, insurance agents and producers, "
        "real estate agents. not: store associates -> retail"
    ),
    "marketing": (
        "brand, growth, campaigns, SEO, paid media, media planning/buying, product marketing, CRM marketing, "
        "events marketing"
    ),
    "operations": (
        "runs business processes: business/revenue operations, office and facilities operations, "
        "operations managers, chiefs of staff. Not a fallback for jobs that fit nothing else"
    ),
    "finance": (
        "FP&A, corporate finance, treasury, investment, corporate development, investor relations, banking "
        "analysts. not: bookkeeping and the close -> accounting"
    ),
    "hr": (
        "people operations, HR business partners, compensation and benefits, employee relations, learning "
        "and talent development. not: hiring -> recruiting"
    ),
    "customer_success": (
        "owns existing customers after the sale: onboarding, adoption, retention, renewals, CSMs. "
        "not: answering tickets or calls -> customer_support"
    ),
    "security": (
        "information/cyber security, application security, security engineering. "
        "not: physical or workplace safety -> operations; AML/KYC -> compliance"
    ),
    "devops": (
        "infrastructure, cloud, CI/CD, SRE, platform reliability, system administration. "
        "not: IT help desk -> customer_support"
    ),
    "legal": "lawyers, counsel, paralegals, contracts, legal operations",
    "healthcare": (
        "clinical and care work: nurses, physicians, therapists, medical technicians, behavioural and mental "
        "health staff (RBT, ABA), social workers, caregivers. not: software, sales or admin jobs at a "
        "healthcare employer (classify those by function)"
    ),
    "research": (
        "scientific R&D, lab science, research scientists in any field (environmental, food, chemistry, "
        "biology). not: ML research -> machine_learning; market research -> marketing"
    ),
    "consulting": "advises clients: management/strategy consulting, professional services, implementation consultants",
    "project_management": (
        "delivers projects and programs: project/program managers, PMO, project coordinators, construction "
        "project managers"
    ),
    "quality_assurance": "software and product testing, test automation, QA/QC inspection",
    "hardware_engineering": (
        "degree-level engineering design: electrical, mechanical, firmware, aerospace, manufacturing and test "
        "engineers. not: technicians, machine operators, mechanics -> skilled_trades"
    ),
    "content_writing": "writing and editing: copywriting, technical writing, editorial, content strategy",
    "translation": (
        "professional translation, interpreting, localisation. "
        "not: AI trainer roles that require a language -> ai_data_training"
    ),
    "education": "teaching, tutoring, instructional design, training delivery, childcare educators",
    "construction": (
        "construction site work and management: site supervisors, superintendents, estimators, civil/site "
        "engineers, labourers. not: individual tradespeople -> skilled_trades"
    ),
    "accounting": "bookkeeping, general ledger, AP/AR, month-end close, tax, external audit. not: FP&A -> finance",
    "compliance": (
        "regulatory compliance, AML/KYC, MLRO, licensing, compliance monitoring, compliance-focused internal audit"
    ),
    "risk_management": "risk assessment and governance: credit, market, operational, enterprise risk",
    "recruiting": "hiring: recruiters, sourcers, talent acquisition (including TA partners and directors)",
    "customer_support": (
        "resolves customer issues: help desk, IT support, call centres, ticket queues, benefits and claims "
        "service representatives"
    ),
    "logistics_supply_chain": (
        "warehouse, fulfilment, procurement, supply chain, and all driving jobs (delivery, CDL, couriers, "
        "driver/data collectors)"
    ),
    "administrative": "administrative and executive assistants, receptionists, office clerks, data entry",
    "insurance": (
        "only underwriting, claims adjusting and actuarial work. not: agents/producers -> sales; benefits "
        "service reps -> customer_support"
    ),
    "media_production": (
        "journalism and reporting, video/audio production and editing, broadcast, photography, live event "
        "production crews. not: media buying/planning -> marketing"
    ),
    "hospitality": (
        "food, beverage and lodging service: cooks, chefs, baristas, servers, bartenders, housekeepers, hotel "
        "staff, flight attendants. not: event marketing -> marketing"
    ),
    "real_estate": (
        "property management, leasing, real estate development and acquisitions. not: agents -> sales; "
        "maintenance staff -> skilled_trades; housekeeping -> hospitality"
    ),
    "skilled_trades": (
        "hands-on trade and technician work: electricians, HVAC, plumbers, welders, mechanics, auto body and "
        "painters, maintenance technicians, machine operators, assemblers, production line workers, field "
        "service technicians"
    ),
    "retail": (
        "store-based work: sales associates, cashiers, store managers and assistant managers, merchandisers, "
        "stock associates. not: B2B account sales -> sales; online/phone support -> customer_support"
    ),
    "ai_data_training": (
        "freelance/contract AI training, rating, annotation and data labelling, including language-specific "
        "AI trainer roles. not: building models -> machine_learning; professional translation -> translation"
    ),
}

VALID_CATEGORIES = CANONICAL_CATEGORIES

_SHARED_RULES = """- Decide from the title first, then the responsibilities. Ignore company descriptions, benefits,
  EEO/legal text, compensation, and location.
- Classify the job function, not its industry or workplace: what the person does all day. A software
  engineer at an insurer is software_engineering; a recruiter at a hospital is recruiting.
- Each allowed category has a definition; "not:" clauses say where similar jobs go.
- operations is only for roles whose main work is running business processes. It is not a fallback:
  if nothing fits well, choose the category whose definition is closest to the day-to-day work.
- category must be one slug from the allowed list. Never invent or transform a slug."""


def _build_category_cards() -> str:
    """Render one definition line per allowed category.

    Indexes CATEGORY_DEFINITIONS directly so a canonical slug without a
    definition fails loudly; test_every_canonical_category_has_exactly_one_definition
    catches that in CI.
    """
    return "\n".join(f"- {slug}: {CATEGORY_DEFINITIONS[slug]}" for slug in VALID_CATEGORIES)


def _truncate_description(description: str) -> str:
    truncated_desc = description[:MAX_DESCRIPTION_LENGTH]
    if len(description) > MAX_DESCRIPTION_LENGTH:
        truncated_desc += "..."
    return truncated_desc


def _build_classification_prompts(title: str, description: str) -> tuple[str, str]:
    """Build deterministic system/user prompts for classification."""
    truncated_desc = _truncate_description(description)

    system_prompt = f"""You classify job postings into exactly one allowed category slug.
Rules:
{_SHARED_RULES}
- Return JSON only: {{"category":"<allowed_slug>"}}"""

    user_prompt = f"""Allowed categories:
{_build_category_cards()}

Title: {title}
Description: {truncated_desc}

Return JSON only, example: {{"category":"software_engineering"}}

/no_think"""

    return system_prompt, user_prompt


def _build_batch_classification_prompts(jobs: list[tuple[str, str]]) -> tuple[str, str]:
    """Build prompts that classify multiple jobs in one model request."""
    system_prompt = f"""You classify job postings into exactly one allowed category slug.
Rules:
- Treat each job independently
{_SHARED_RULES}
- Return JSON only: [{{"id":"0","category":"<allowed_slug>"}}]
- Every input id must appear exactly once"""

    payload = [
        {
            "id": str(index),
            "title": title,
            "description": _truncate_description(description or ""),
        }
        for index, (title, description) in enumerate(jobs)
    ]
    user_prompt = f"""Allowed categories:
{_build_category_cards()}

Jobs JSON:
{json.dumps(payload, ensure_ascii=True, separators=(",", ":"))}

Return JSON only, one object per input id.

/no_think"""
    return system_prompt, user_prompt
