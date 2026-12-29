"""Зависимость между DAGMan. Не занимать слот до подтверждённого возврата H/C."""
from pathlib import Path
import re
import sys

from dependency import folder, pre


def wait(key):
    m = re.fullmatch(r"(laf1|exp1)(p[sm][abcdefo])", key)
    if not m:
        raise ValueError("unknown field pair")
    state = Path("..", m[1]+".status")
    if state.exists():
        data = state.read_text()
        match = re.search(r'Node = "'+m[2]+r'";\s+NodeStatus = (\d+);', data)
        if match and int(match[1]) in (6, 7):
            raise ValueError("failed or unreachable pair "+key)
    pre([key])
    if not (folder(key)/"result/point.json").is_file():
        raise ValueError("missing pair "+key)


if __name__ == "__main__":
    try:
        wait(sys.argv[1])
    except Exception as exc:
        Path("dependency.error").write_text(str(exc)+"\n")
        raise
