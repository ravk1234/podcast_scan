from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def test_initial_migration_creates_all_tables(tmp_path):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    assert set(inspect(create_engine(url)).get_table_names()) == {
        "alembic_version",
        "budget_settings",
        "episode_matches",
        "episodes",
        "monitor_runs",
        "monitor_settings",
        "podcasts",
        "scans",
        "usage_entries",
    }
