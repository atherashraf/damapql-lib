from app.plra.scripts.allocate_teams import allocate_teams_and_tasks
from app.plra.scripts.dump_data import (
    create_candidate_users,
    dump_candidates_data,
)
from app.plra.scripts.reset_candidates_data import reset_candidates_data
from digitalarzengine.utils.singletons import da_logger


def bootstrap_process(
    assessment_type: str = "AD_Survey",
    team_size: int = 5,
    confirm: bool = False,
):
    if not confirm:
        answer = input(
            "⚠️  This will RESET all candidate data, re-import candidates, "
            "regenerate users + 2FA QRs, and allocate teams/tasks.\n"
            "Type RESET to continue: "
        ).strip()
        if answer != "RESET":
            da_logger.warning("Bootstrap process cancelled.")
            return

    reset_candidates_data(confirm=True)
    dump_candidates_data(assessment_type=assessment_type)
    create_candidate_users(application_code="PLRA", role_name="candidate")
    allocate_teams_and_tasks(assessment_type=assessment_type, team_size=team_size)

    da_logger.success("Bootstrap process completed successfully.")