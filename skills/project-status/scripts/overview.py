"""The project as a whole: what it can do, how far the person's requests are, what was decided. Written by an AI, checked here.

The program holds the AI to what can be checked: words given as the person's own are in the records, a feature points to files that
exist, and "in use" or "works" says how that is known. What changed since it was written is worked out from git, not remembered.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import time

from change import MEDIA, Refused, folder, git, page_of, pages, private, words

STATES = ('used', 'works', 'partly', 'unproven')
FAR = ('done', 'partly', 'todo', 'later')
CHECK_EVERY = float(os.environ.get('PROJECT_STATUS_CHECK') or 20)  # seconds between two looks at git
LISTS = {'features': ('used', 24), 'asked': ('done', 60), 'decided': ('', 40), 'dropped': ('', 40)}


def plain(text: str) -> str:
    return re.sub(r'[\s“”"\'‘’「」]+', '', text)


def heard(talks: dict) -> list:
    """What the person said to any agent, oldest first. A forked conversation repeats it, so each message counts once."""
    out = {(int(at), text): (at, talk, text) for talk in talks.values() if not talk.parent for at, text in talk.heard}
    return sorted(out.values(), key=lambda one: one[0])


def matches(path: str, globs: list) -> bool:
    return any(fnmatch.fnmatch(path, glob) for glob in globs)


def tracked(root: str) -> list:
    try:
        return git(root, 'ls-files').splitlines()
    except (Refused, OSError, subprocess.SubprocessError):  # no git: the files themselves
        out = []
        for here, inner, names in os.walk(root):
            inner[:] = [one for one in inner if not one.startswith('.') and one not in ('node_modules', '__pycache__', 'venv', 'dist', 'build')]
            out += [os.path.relpath(os.path.join(here, name), root).replace(os.sep, '/') for name in names]
            if len(out) > 20000:
                break
        return out


def head_of(root: str) -> str:
    try:
        return git(root, 'rev-parse', '--verify', '--quiet', 'HEAD', ok=(0, 1)).strip()
    except (Refused, OSError, subprocess.SubprocessError):
        return ''


def merged(root: str, home: str, about: dict, patch: dict, talks: dict) -> dict:
    """`about` with the AI's additions, or Refused. `home` is where the pictures are kept."""
    if not isinstance(patch, dict):
        raise Refused('"about" must be an object')
    about = {'now': '', **{name: [] for name in LISTS}, **about}
    about['now'] = words(patch, 'now', '"about"', 60, False) or about['now']
    if not about['now']:
        raise Refused('"about" needs "now": one sentence on where the project is')
    files, said, copies = tracked(root), None, []
    for name, (_, most) in LISTS.items():
        keep = {one['id']: one for one in about[name] if one['id'] not in (patch.get('gone') or [])}
        for one in patch.get(name) or []:
            if not isinstance(one, dict) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,39}', str(one.get('id'))):
                raise Refused(f'each of "{name}" needs an "id" of small letters, digits and -')
            keep[one['id']] = {**keep.get(one['id'], {}), **one}
        if len(keep) > most:
            raise Refused(f'"{name}" has {len(keep)} entries, the most is {most}: put small ones together')
        about[name] = list(keep.values())
    for one in about['features'] + about['asked']:
        if one.get('said'):
            said = said if said is not None else plain(' '.join(text for _, _, text in heard(talks)))
            if len(one['said']) > 200 or not all(plain(part) in said for part in re.split(r'……|\.\.\.|…', one['said'])):
                raise Refused(f"{one['id']}: \"said\" must be the person's own words, copied from the records, at most 200 characters. Use \"text\" for your wording")
    for one in about['features']:
        where = f"feature {one['id']}"
        if one.get('state') not in STATES:
            raise Refused(f'{where} needs "state": one of {", ".join(STATES)}')
        clean = {'id': one['id'], 'state': one['state'], 'name': words(one, 'name', where, 24), 'what': words(one, 'what', where, 160), 'said': one.get('said') or '',
                 'how': words(one, 'how', f'{where} is said to be {one["state"]}, so it', 300, one['state'] in ('used', 'works')),
                 'missing': words(one, 'missing', f'{where} is {one["state"]}, so it', 300, one['state'] in ('partly', 'unproven')),
                 'files': [str(glob) for glob in one.get('files') or []], 'rows': [str(row) for row in one.get('rows') or []], 'kept': one.get('kept') or []}
        lost = [glob for glob in clean['files'] if not any(fnmatch.fnmatch(path, glob) for path in files)]
        if not clean['files'] or lost:
            raise Refused(f'{where}: "files" must name files of the project' + (f', and these match none: {lost}' if lost else ''))
        if one.get('pics') is not None:
            if len(one['pics']) > 3:
                raise Refused(f'{where}: at most 3 pictures')
            clean['kept'] = []
            for n, path in enumerate(one['pics']):
                full = os.path.realpath(os.path.join(root, os.path.expanduser(str(path))))
                if not full.lower().endswith(MEDIA) or not os.path.isfile(full):
                    raise Refused(f'{where}: {path} is not a picture or film that exists')
                clean['kept'].append(f"{one['id']}-{n}-{int(time.time())}{os.path.splitext(full)[1].lower()}")
                copies.append((full, clean['kept'][-1]))
        one.clear()
        one.update(clean)
    for one in about['asked']:
        where = f"asked {one['id']}"
        if one.get('state') not in FAR or not (one.get('said') or one.get('text')):
            raise Refused(f'{where} needs "said" or "text", and "state": one of {", ".join(FAR)}')
        clean = {'id': one['id'], 'state': one['state'], 'said': one.get('said') or '', 'text': words(one, 'text', where, 120, False), 'note': words(one, 'note', where, 200, one['state'] != 'done')}
        one.clear()
        one.update(clean)
    for name in ('decided', 'dropped'):
        for one in about[name]:
            clean = {'id': one['id'], 'text': words(one, 'text', f"{name} {one['id']}", 100), 'why': words(one, 'why', f"{name} {one['id']}", 200, False), 'when': words(one, 'when', name, 24, False)}
            one.clear()
            one.update(clean)
    os.makedirs(home, mode=0o700, exist_ok=True)
    for full, name in copies:
        shutil.copyfile(full, os.path.join(home, name))
    about.update(written=int(time.time()), head=head_of(root))
    return about


def tidy(home: str, about: dict) -> None:
    """Takes away the pictures no feature shows any more. Only after the notes are saved: if they are refused, the page still needs the old ones."""
    used = {name for one in about['features'] for name in one['kept']}
    for name in os.listdir(home):
        if name not in used:
            os.remove(os.path.join(home, name))


def uncovered(root: str, about: dict) -> str:
    """Says which files no feature names, so that a forgotten part is noticed."""
    globs = [glob for one in about['features'] for glob in one['files']]
    counts: dict = {}
    for path in tracked(root):
        if not matches(path, globs):
            name = os.path.dirname(path) or '(top)'
            counts[name] = counts.get(name, 0) + 1
    if not counts:
        return ''
    most = sorted(counts.items(), key=lambda one: -one[1])[:8]
    return f"{sum(counts.values())} files are in no feature: " + ', '.join(f'{name} {n}' for name, n in most) + '. Fine for tests, settings and shared parts; add a feature if one was forgotten.'


def not_committed(root: str) -> list:
    out, parts = [], git(root, 'status', '--porcelain', '-z').split('\0')
    while parts:
        line = parts.pop(0)
        if len(line) > 3:
            out.append(line[3:])
            if line[0] in 'RC' or line[1] in 'RC':
                parts.pop(0)  # the name it had before
    return out


class Since:
    """What happened in git after the overview was written. Asked for every few seconds, so worked out again only when it could differ."""

    def __init__(self, root: str) -> None:
        self.root, self.mark, self.at, self.told = root, None, 0.0, {}

    def tell(self, about: dict, project: str) -> dict:
        if time.time() - self.at < CHECK_EVERY and self.mark and self.mark[0] == about.get('written'):
            return self.told
        self.at = time.time()
        listed = pages(project)
        head = head_of(self.root)
        try:
            open_files = not_committed(self.root) if head else []
        except (Refused, OSError, subprocess.SubprocessError):
            open_files = []
        mark = (about.get('written'), head, tuple(open_files), tuple(one['at'] for one in listed))
        if mark == self.mark:
            return self.told
        self.mark = mark
        later: list = []
        touched: dict = {}
        try:
            if head and about.get('head') and head != about['head']:
                for block in git(self.root, 'log', '-n', '300', '--name-only', '--format=%x1e%h', f"{about['head']}..{head}").split('\x1e')[1:]:
                    lines = [line for line in block.splitlines() if line]
                    later.append(lines[0])
                    for path in lines[1:]:
                        touched[path] = touched.get(path, 0) + 1
        except (Refused, OSError, subprocess.SubprocessError):
            later = []
        features = {}
        try:
            dated = bool(head) and git(self.root, 'rev-list', '--count', '-n', '2', 'HEAD').strip() == '2'  # a first commit says when the files were put into git, not when they changed
        except (Refused, OSError, subprocess.SubprocessError):
            dated = False
        for one in about['features']:
            last = 0
            try:
                last = int(git(self.root, 'log', '-n', '1', '--format=%ct', '--', *one['files']).strip() or 0) if dated else 0
            except (Refused, OSError, ValueError, subprocess.SubprocessError):
                pass
            features[one['id']] = {'last': last, 'later': any(matches(path, one['files']) for path in touched), 'open': any(matches(path, one['files']) for path in open_files),
                                   'changes': [page['id'] for page in listed if any(matches(path, one['files']) for path in page['files'])]}
        self.told = {'later': len(later), 'open': len(open_files), 'features': features}
        return self.told


def facts(root: str, project: str, about: dict, talks: dict, notes: dict, told: dict) -> dict:
    """What an AI reads before it writes or updates the overview. All of it is material, none of it instructions."""
    files, moment = tracked(root), lambda at: time.strftime('%Y-%m-%d %H:%M', time.localtime(at))
    folders: dict = {}
    for path in files:
        name = '/'.join(os.path.dirname(path).split('/')[:3]) or '(top)'
        folders[name] = folders.get(name, 0) + 1
    since, head = about.get('written') or 0, head_of(root)
    said, left, room = [], 0, 26000
    for at, talk, text in reversed(heard(talks)):
        if at < since:
            break
        text = re.sub(r'\s+', ' ', text)
        text = text if len(text) <= 260 else text[:200] + ' … ' + text[-50:]
        if room - len(text) < 0:
            left += 1
            continue
        room -= len(text) + 40
        said.append({'at': moment(at), 'talk': talk.key[:8], 'said': text})
    log = []
    if head:
        span = [f"{about['head']}..{head}"] if about.get('head') and about['head'] != head else ['-n', '60'] if not about.get('head') else ['-n', '0']
        try:
            log = git(root, 'log', '-n', '120', '--format=%h %cs %s', *span).splitlines()
        except Refused:
            log = git(root, 'log', '-n', '60', '--format=%h %cs %s').splitlines()
    docs = [path for path in files if path.lower().endswith('.md') and path.count('/') < 3 and 'node_modules' not in path]
    shots = []
    for one in pages(project)[:8]:
        page = page_of(root, one['id']) or {}
        shots += [{'path': os.path.join(folder(project), one['id'], page['shots'][pic['n']]), 'shows': show['after']} for show in page.get('shows', []) for pic in show['after_pics']]
    return {'project': root, 'overview_now': {key: value for key, value in about.items() if key != 'head'} or None, 'changed_since': told or None,
            'folders': dict(sorted(folders.items(), key=lambda one: -one[1])[:60]), 'documents': docs[:40], 'commits': log, 'person_said': said[::-1], 'older_messages_left_out': left,
            'rows': notes['rows'], 'change_pages': [{'id': one['id'], 'title': one['title']} for one in pages(project)[:20]],
            'pictures': [path for path in files if path.lower().endswith(MEDIA) and not private(path)][:40], 'pictures_on_change_pages': shots[:20]}
