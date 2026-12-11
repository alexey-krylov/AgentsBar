#!/usr/bin/python3
# <xbar.title>Agents Bar</xbar.title>
# <xbar.version>1.1.1</xbar.version>
# <xbar.desc>Follow Claude Code, Codex, Hooch Code and Kimi Code sessions in the macOS menu bar.</xbar.desc>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agentsbar.app import main

if __name__ == "__main__":
    sys.exit(main())
