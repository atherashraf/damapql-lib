"""
DAMapQL Project Database Bootstrap Command
==========================================

Sequence:
    1. Create PostgreSQL databases defined in DCH_DATABASES and install PostGIS extensions.
    2. Synchronize database schemas (auth, dch, and any comma-separated extra_app_labels).
    3. Register DCH_DATABASES connections into `dch_db_connection`.
    4. Load initial fixtures (.json and .gpkg) for auth, dch, and any extra_app_labels.
    5. Create an initial superuser account (interactive; skipped in --yes mode).

Usage:
    python -m app.damapql.manage init_project_db
    python -m app.damapql.manage init_project_db --extra_app_labels plra
    python -m app.damapql.manage init_project_db --extra_app_labels plra,wasa --update_connections true --yes true
"""


from pathlib import Path
from typing import Optional

from settings import APP_BASE_DIR, DA_APPS
from .auth import createsuperuser  # adjust module path if defined elsewhere in manage/
from .data_management import loaddata
from .db import add_db_connection, create_dch_databases, sync_schema
from .helpers import _to_bool



def _parse_app_labels(extra_app_labels: Optional[str]) -> list[str]:
    """
    Build ordered, deduplicated list of app labels:
    always starts with core DAMapQL apps ('auth', 'config_registry', 'dch'),
    followed by any comma-separated `extra_app_labels`.
    """
    ordered = [
        label
        for label in ("auth", "config_registry", "dch")
        if label in DA_APPS
    ]
    if extra_app_labels:
        for raw in str(extra_app_labels).split(","):
            label = raw.strip()
            if label and label not in ordered:
                if label not in DA_APPS:
                    raise ValueError(f"App label '{label}' not found in DA_APPS.")
                ordered.append(label)
    return ordered


def _confirm_step(step_label: str, description: str, auto_yes: bool = False) -> str:
    """
    Prompt the user before executing a bootstrap step.
    Returns:
        "run"   -> user confirmed ('y' / 'yes')
        "skip"  -> user skipped this step ('s' / 'skip')
        "abort" -> user declined or cancelled ('n' / 'no' / Ctrl+C / EOF)
    """
    print("\n========================================")
    print(step_label)
    print(f"Action: {description}")
    print("========================================")

    if auto_yes:
        print("⚡ Auto-confirmed (--yes)")
        return "run"

    while True:
        try:
            answer = (
                input("Proceed with this step? [y]es / [s]kip / [n]o (abort) [y/s/N]: ")
                .strip()
                .lower()
            )
        except (KeyboardInterrupt, EOFError):
            print("\n🛑 Aborted by user.")
            return "abort"

        if answer in {"y", "yes"}:
            return "run"
        if answer in {"s", "skip"}:
            print(f"⏭️  Skipped: {step_label}")
            return "skip"
        if answer in {"", "n", "no"}:
            print(f"🛑 Stopped at: {step_label}")
            return "abort"

        print("Please enter 'y' (yes), 's' (skip), or 'n' (abort).")


def _sync_app_schemas(app_labels: list[str]) -> None:
    """Synchronize database schemas for all target apps in dependency order."""
    for label in app_labels:
        print(f"\n🔄 Synchronizing schema for '{label}'...")
        sync_schema(app_label=label)


def _load_app_fixtures(app_labels: list[str], yes: bool = False) -> None:
    """
    Load fixtures from each app's `<app_path>/fixtures` directory using folder-aware `loaddata`.
    Skips cleanly if an app has no `fixtures` directory.
    """
    for label in app_labels:
        ap = DA_APPS.get(label)
        if not ap:
            continue
        fixtures_dir = Path(APP_BASE_DIR) / ap["path"].replace(".", "/") / "fixtures"
        if not fixtures_dir.exists() or not fixtures_dir.is_dir():
            print(f"⏭️  No fixtures folder for '{label}' ({fixtures_dir}) — skipping.")
            continue

        print(f"\n📂 Loading fixtures for '{label}' from {fixtures_dir}...")
        loaddata(app_label=label, yes=yes)


def _run_createsuperuser(auto_yes: bool = False) -> None:
    """Run createsuperuser interactively (or skip in non-interactive --yes mode)."""
    if auto_yes:
        print("⏭️  Skipping interactive createsuperuser in --yes mode (run `createsuperuser` separately if needed).")
        return
    createsuperuser()


def init_project_db(
    extra_app_labels: Optional[str] = None,
    update_connections: bool = False,
    yes: bool = False,
) -> None:
    """
    Interactive project database bootstrap with per-step confirmation [y/s/N]:
      1. Create DCH PostgreSQL databases & PostGIS extensions
      2. Sync schemas for auth, dch, and extra_app_labels
      3. Register DCH_DATABASES in DBConnection
      4. Load fixtures (.json / .gpkg) for auth, dch, and extra_app_labels
      5. Create superuser account

    CLI Usage:
        python -m app.damapql.manage init_project_db --extra_app_labels plra
        python -m app.damapql.manage init_project_db --extra_app_labels plra,wasa --update_connections true --yes true
    """
    update_connections = _to_bool(update_connections)
    yes = _to_bool(yes)
    target_apps = _parse_app_labels(extra_app_labels)
    apps_display = ", ".join(target_apps)

    steps = [
        (
            "🚀 [1/5] Create DCH Databases & PostGIS Extensions",
            "Create PostgreSQL databases defined in DCH_DATABASES and install PostGIS extensions.",
            lambda: create_dch_databases(),
        ),
        (
            f"🚀 [2/5] Synchronize Schemas ({apps_display})",
            f"Create/update database tables and foreign keys for: {apps_display}.",
            lambda: _sync_app_schemas(target_apps),
        ),
        (
            "🚀 [3/5] Register DCH_DATABASES in DBConnection",
            f"Insert configured databases into 'dch_db_connection' (update={update_connections}).",
            lambda: add_db_connection(update=update_connections),
        ),
        (
            f"🚀 [4/5] Load Fixtures ({apps_display})",
            f"Load all .json and .gpkg fixtures from each app's fixtures folder ({apps_display}).",
            lambda: _load_app_fixtures(target_apps, yes=yes),
        ),
        (
            "🚀 [5/5] Create Superuser",
            "Create an initial admin superuser account.",
            lambda: _run_createsuperuser(auto_yes=yes),
        ),
    ]

    for step_label, description, step_fn in steps:
        decision = _confirm_step(step_label, description, auto_yes=yes)
        if decision == "abort":
            return
        if decision == "skip":
            continue
        step_fn()

    print("\n🎉 Project database initialization complete!")