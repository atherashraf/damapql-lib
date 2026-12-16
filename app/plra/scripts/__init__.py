from app.plra.scripts.bootstrap_process import bootstrap_process
from app.plra.scripts.dump_data import dump_candidates_data, create_candidate_users
from app.plra.scripts.reset_candidates_data import reset_candidates_data
from app.plra.scripts.send_onboarding_emails import send_candidate_onboarding_emails

COMMANDS = {
    "dump_candidates_data": dump_candidates_data,
    "create_candidate_users": create_candidate_users,
    "reset_candidates_data": reset_candidates_data,
    "bootstrap_process": bootstrap_process,
    "send_candidate_onboarding_emails": send_candidate_onboarding_emails,
}