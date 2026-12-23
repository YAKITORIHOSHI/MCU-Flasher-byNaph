"""Stage the optional Uno core and own the Windows compiler process tree."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.modules.windows_tool_session import contain_current_process


def _stage_board(core: Path, hardware: Path) -> None:
    core = core.resolve(strict=True)
    hardware.parent.mkdir(parents=True)
    if str(core).startswith("\\\\"):
        # NTFS junctions cannot refer to boards on a network share.
        shutil.copytree(core, hardware)
        return
    command = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/cmd.exe"
    line = f'"{command}" /d /v:off /c mklink /J "%MCU_SIM_BOARD_LINK%" "%MCU_SIM_BOARD_SOURCE%"'
    result = subprocess.run(line, executable=str(command), capture_output=True,
                            env=dict(os.environ, MCU_SIM_BOARD_LINK=str(hardware),
                                     MCU_SIM_BOARD_SOURCE=str(core)),
                            timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode or not hardware.samefile(core):
        raise OSError(f"Could not prepare Arduino CLI access to {core}.")


def main() -> int:
    core, hardware, *command = sys.argv[1:]
    try:
        contain_current_process()
        if core:
            _stage_board(Path(core), Path(hardware))
        return subprocess.call(command, stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Could not start the Arduino build. {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
