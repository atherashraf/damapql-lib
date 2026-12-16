# app/plra/scripts/__main__.py
from app.damapql.manage.main import run_cli
from app.plra.scripts import COMMANDS

if __name__ == "__main__":
    run_cli(
        commands=COMMANDS,
        prog="python -m app.plra.scripts",
        description="PLRA Assessment Management CLI",
    )