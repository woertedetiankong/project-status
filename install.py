#!/usr/bin/env python3
"""Puts the project-status skill into the AI tools on this computer, or takes it out again.

  python3 install.py            install or update it in every tool found (Claude Code, Codex, Antigravity)
  python3 install.py --remove   remove it from them
"""

import os
import shutil
import sys

SOURCE = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'skills', 'project-status')
HOME = os.path.expanduser('~')
TOOLS = {  # the tool, a folder that shows it is used here, where it looks for personal skills
    'Claude Code': (os.environ.get('CLAUDE_CONFIG_DIR') or HOME + '/.claude', 'skills'),
    'Codex': (os.environ.get('CODEX_HOME') or HOME + '/.codex', 'skills'),
    'Antigravity': (HOME + '/.gemini/config', 'skills'),
}


def main() -> None:
    remove, found, done = '--remove' in sys.argv, False, False
    for tool, (home, skills) in TOOLS.items():
        if not os.path.isdir(home):
            continue
        found = True
        target = os.path.join(home, skills, 'project-status')
        if os.path.lexists(target):
            mine = os.path.join(target, 'scripts', 'status.py')
            if os.path.islink(target) or not os.path.isfile(mine):
                print(f'{tool}: {target} is something else, left as it is')
                continue
            shutil.rmtree(target)
        if not remove:
            shutil.copytree(SOURCE, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store'))
        print(f"{tool}: {'removed' if remove else 'installed'} ({target})")
        done = True
    if not found:
        print('No Claude Code, Codex or Antigravity was found for this user.')
    if done and not remove:
        print('\nNext, in one of your projects, say to your AI: “Show the project status”.\n下一步：在你的项目里对 AI 说“看看项目现状”。')


if __name__ == '__main__':
    main()
