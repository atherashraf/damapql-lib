# app/damapql/manage/main.py

import argparse
import inspect
import sys
import traceback
from typing import Callable, Mapping

from . import COMMANDS


def run_cli(
    commands: Mapping[str, Callable],
    prog: str = "python -m app.damapql.manage",
    description: str = "Management CLI",
):
    parser = argparse.ArgumentParser(
        prog=prog,
        description=description,
    )

    parser.add_argument(
        "command",
        nargs="?",
        choices=sorted(commands),
        help="Management command to execute",
    )

    args, remaining = parser.parse_known_args()

    if not args.command:
        parser.print_help()
        return

    command = commands[args.command]
    signature = inspect.signature(command)

    command_parser = argparse.ArgumentParser(
        prog=f"{prog} {args.command}",
        description=inspect.getdoc(command),
    )

    for name, param in signature.parameters.items():
        if param.kind not in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            continue

        options = {}

        if param.default is inspect.Parameter.empty:
            options["required"] = True
        else:
            options["default"] = param.default

        if param.annotation in (str, int, float):
            options["type"] = param.annotation

        if isinstance(param.default, bool):
            options["type"] = lambda x: x.lower() in (
                "true", "1", "yes", "y"
            )

        command_parser.add_argument(
            f"--{name}",
            **options,
        )

    params = vars(command_parser.parse_args(remaining))

    try:
        print(f"🛠️ Executing: {args.command}")
        command(**params)

    except Exception:
        print("💥 Execution failed:")
        traceback.print_exc()
        sys.exit(1)


def main():
    run_cli(
        commands=COMMANDS,
        prog="python -m app.damapql.manage",
        description="DAMapQL Management CLI",
    )


if __name__ == "__main__":
    main()