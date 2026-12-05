from alembic.config import Config
from alembic.script import ScriptDirectory


MERGED_HEAD = "009_merge_job_orders_recs"


def migration_script() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config("alembic.ini"))


def upgrade_revisions(script: ScriptDirectory, current: str) -> list[str]:
    return [step.revision.revision for step in script._upgrade_revs("head", current)]


def test_production_job_order_revision_upgrades_to_the_single_merged_head():
    script = migration_script()

    assert script.get_heads() == [MERGED_HEAD]
    assert upgrade_revisions(script, "003_job_orders") == [
        "003_detection_events",
        "003a_detection_timestamp_utc",
        "004_recommendation_history",
        "005_price_catalogs",
        "006_audit_events",
        "007_repair_outcomes",
        "008_ingestion_fingerprint",
        MERGED_HEAD,
    ]


def test_candidate_revision_applies_the_historical_branch_before_the_merge():
    script = migration_script()

    assert upgrade_revisions(script, "008_ingestion_fingerprint") == [
        "003_job_orders",
        MERGED_HEAD,
    ]


def test_all_revision_identifiers_fit_production_alembic_column():
    script = migration_script()

    oversized = sorted(
        revision.revision
        for revision in script.walk_revisions()
        if len(revision.revision) > 32
    )

    assert oversized == []
