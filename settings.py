from pathlib import Path

from app.damapql.dch_settings import DCH_APPS


APP_BASE_DIR = Path(__file__).parent
MEDIA_DIR = APP_BASE_DIR / "media"

DAMAPQL_APP_EXTENSIONS = [
    # "app.wasa.app_extension:configure_wasa_extension",
    # "app.survey.app_extension:configure_survey_extension",
]

DA_APPS = {**{
    # "wasa": {"path": "app.wasa", "db_key": DEFAULT_APP_DB_KEY,
    #          "base": "app.wasa.utils.adapters.db.WASABase"},
}, **DCH_APPS}
def get_model_bases() -> list[type]:
    """
    Return every declarative model base used by the host project.

    This function is application-specific and is consumed by
    DAMapQL management and model-discovery utilities.
    """
    from app.damapql.utils.adapters.db import DBBase
    return [
        DBBase
    ]
