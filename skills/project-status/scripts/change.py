"""One change of a project: what git says about it, and the page an AI writes about it.

Everything that can be counted or quoted comes from git here, not from the AI: the files, the line counts, which parts were touched,
and the code itself. The page is refused when a changed file is missing from it, or when something is called tested without saying how.
Nothing is written to the project. Pages, their pictures and the copies to test in are kept in ~/.project-status.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time

from board import HOME, id_of, load, notes_of, save

EMPTY_TREE = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'
MEDIA = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.mp4', '.webm', '.mov')
PRIVATE = ('.env', '.env.*', '*.pem', '*.key', '*.p12', 'id_rsa*', 'id_ed25519*', 'credentials*.json', 'secrets.json', 'secrets.y*ml', 'secrets.toml')
SHOWN = ('.env.example', '.env.sample', '.env.template', '*.pub')
BIG = 5_000_000  # an untracked file above this size is not copied
PATCH = 40_000
CHECKED = ('run', 'fake', 'none')  # really run, run only with made-up data, not checked


class Refused(ValueError):
    """Says in one sentence what to correct."""


def git(root: str, *args: str, ok=(0,)) -> str:
    # The person's own git settings must not change what is read, and reading must not take the lock another agent may need to commit.
    done = subprocess.run(['git', '-C', root, '-c', 'core.quotepath=off', '-c', 'core.fsmonitor=false', '-c', 'diff.autoRefreshIndex=false', *args],
                          capture_output=True, timeout=120, env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    if done.returncode not in ok:
        raise Refused(done.stderr.decode(errors='replace').strip() or f'git {args[0]} failed')
    return done.stdout.decode(errors='replace')


def drop(path: str) -> None:
    if os.name != 'nt':
        return shutil.rmtree(path, ignore_errors=True)
    if not os.path.lexists(path):
        return
    def writable(act, target, _):
        try:
            if not os.path.islink(target):
                os.chmod(target, 0o700)
            act(target)
        except OSError:
            pass
    try:
        shutil.rmtree(path, **({'onexc': writable} if sys.version_info >= (3, 12) else {'onerror': writable}))
    except OSError:
        pass


def private(path: str) -> bool:
    name = os.path.basename(path).lower()
    return any(fnmatch.fnmatch(name, one) for one in PRIVATE) and not any(fnmatch.fnmatch(name, one) for one in SHOWN)


def commit(root: str, ref: str) -> str:
    try:
        return git(root, 'rev-parse', '--verify', '--quiet', '--end-of-options', ref + '^{commit}').strip()
    except Refused:
        raise Refused(f'git does not know "{ref}"') from None


def main_branch(root: str) -> str:
    names = git(root, 'for-each-ref', '--format=%(refname:short)', 'refs/heads').split()
    head = git(root, 'symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD', ok=(0, 1)).strip()
    return next((one for one in (head.split('/', 1)[-1], 'main', 'master') if one in names), '')


class Change:
    """`before` and `after` are commits. `after` is None for work that is not committed yet."""

    def __init__(self, root: str, ref: str = '') -> None:
        self.root = root
        if not os.path.exists(os.path.join(root, '.git')):
            raise Refused('This project has no git, so what changed cannot be told exactly.')
        if not git(root, 'rev-parse', '--verify', '--quiet', 'HEAD', ok=(0, 1)).strip():
            raise Refused('This project has no commit yet, so there is nothing to compare with.')
        main = main_branch(root)
        here = git(root, 'symbolic-ref', '--quiet', '--short', 'HEAD', ok=(0, 1)).strip()
        if not ref:
            ref = 'uncommitted' if git(root, 'status', '--porcelain').strip() else here if main and here and here != main else 'HEAD'
        if ref == 'uncommitted':
            self.before, self.after = commit(root, 'HEAD'), None
        elif '..' in ref:
            old, new = re.split(r'\.{2,3}', ref, maxsplit=1)
            self.before, self.after = commit(root, old or 'HEAD'), commit(root, new or 'HEAD')
            if '...' in ref:
                self.before = git(root, 'merge-base', self.before, self.after).strip()
        elif main and ref != main and git(root, 'for-each-ref', 'refs/heads/' + ref).strip():
            self.after = commit(root, ref)
            self.before = git(root, 'merge-base', main, self.after).strip()
        else:
            self.after = commit(root, ref)
            parents = git(root, 'rev-list', '--parents', '-n', '1', self.after).split()[1:]
            self.before = parents[0] if parents else EMPTY_TREE
        self.files = self.read()
        if not self.files:
            raise Refused(f'Nothing changed in "{ref}".')

    def diff(self, *args: str) -> str:
        return git(self.root, 'diff', '--no-ext-diff', '--no-textconv', '--no-color', '--submodule=short', '--src-prefix=a/', '--dst-prefix=b/', '-M', *args, self.before, *([self.after] if self.after else []))

    def read(self) -> list:
        out, parts = [], self.diff('--numstat', '-z').split('\0')
        while parts:
            head = parts.pop(0)
            if not head:
                continue
            add, gone, path = head.split('\t', 2)
            was = path
            if not path:
                was, path = parts.pop(0), parts.pop(0)
            out.append({'path': path, 'was': was, 'add': 0 if add == '-' else int(add), 'del': 0 if gone == '-' else int(gone), 'binary': add == '-'})
        if self.after is None:
            for path in filter(None, git(self.root, 'ls-files', '--others', '--exclude-standard', '-z').split('\0')):
                text = self.text(path)
                out.append({'path': path, 'was': None, 'add': len(text.splitlines()) if text is not None else 0, 'del': 0, 'binary': text is None, 'new': True})
        return sorted(out, key=lambda one: one['path'])

    def text(self, path: str, side: str = 'after'):
        """The file's text, or None when it is absent, private, very big or not text."""
        if private(path):
            return None
        if side == 'before' or self.after:
            try:
                body = git(self.root, 'show', f'{self.before if side == "before" else self.after}:{path}')
            except Refused:
                return None
            return None if '\0' in body[:8000] else body
        full = os.path.join(self.root, path)
        if os.path.islink(full) or not os.path.isfile(full) or os.path.getsize(full) > BIG:
            return None
        with open(full, 'rb') as file:
            body = file.read()
        return None if b'\0' in body[:8000] else body.decode(errors='replace')

    def patches(self) -> dict:
        out = {}
        for part in re.split(r'(?m)^(?=diff --git )', self.diff()):
            start = part.find('\n@@')
            names = re.findall(r'(?m)^(?:\+\+\+|---) ("?)[ab]/(.+?)\1\t?$', part[:max(start, 0)])
            if names:
                quoted, name = names[-1]
                name = re.sub(r'\\(.)', lambda one: {'t': '\t', 'n': '\n'}.get(one.group(1), one.group(1)), name) if quoted else name
                if not private(name):
                    out[name] = part[start + 1:]
        for one in self.files:
            if one.get('new'):
                text = self.text(one['path'])
                if text:
                    out[one['path']] = ''.join('+' + line + '\n' for line in text.splitlines())
        return out

    def print(self) -> str:
        """Changes when the work does: names a page about uncommitted work and tells whether it is out of date."""
        mark = hashlib.sha256((self.before + self.diff()).encode())
        for one in self.files:
            if one.get('new'):
                info = os.stat(os.path.join(self.root, one['path']), follow_symlinks=False)
                mark.update(f"{one['path']} {info.st_size} {info.st_mtime_ns}".encode())
        return mark.hexdigest()[:10]

    @property
    def id(self) -> str:
        if self.after is None:
            return 'now-' + self.print()
        single = git(self.root, 'rev-list', '--parents', '-n', '1', self.after).split()[1:2]
        return self.after[:9] if single in ([self.before], []) else f'{self.before[:9]}-{self.after[:9]}'

    def commits(self) -> list:
        if self.after is None:
            return []
        span = [self.after] if self.before == EMPTY_TREE else [f'{self.before}..{self.after}']
        rows = git(self.root, 'log', '-n', '40', '--first-parent', '--format=%h%x1f%ct%x1f%s%x1f%b%x1e', *span).split('\x1e')
        return [dict(zip(('id', 'at', 'title', 'text'), row.strip('\n').split('\x1f'))) for row in rows if row.strip()]

    def mentions(self) -> dict:
        """Files that name a changed file in a line that looks like an import or a link. A hint of what may be reached, not proof."""
        out, changed = {}, {one['path'] for one in self.files}
        for one in self.files[:60]:
            stem = os.path.basename(one['path']).split('.')[0]
            if len(stem) < 3 or stem in ('index', 'main', 'README', '__init__', 'package'):
                continue
            pattern = rf'(import|require|from|include|use|src=|href=|url\().*[^A-Za-z0-9_]{re.escape(stem)}([^A-Za-z0-9_]|$)'
            found = git(self.root, 'grep', '-lIE', pattern, *([self.after] if self.after else []), '--', ok=(0, 1)).splitlines()
            names = [name.split(':', 1)[1] if self.after else name for name in found]
            if names:
                out[one['path']] = [name + (' (changed too)' if name in changed else '') for name in names if name != one['path']][:15]
        return {path: names for path, names in out.items() if names}

    def copies(self) -> dict:
        """The project before and after, side by side, to run and to break. Only what git has, plus new files, without key files."""
        base = os.path.join(HOME, 'copies')
        for old in os.listdir(base) if os.path.isdir(base) else []:
            if time.time() - os.path.getmtime(os.path.join(base, old)) > 86400:
                drop(os.path.join(base, old))
        home = os.path.join(base, f'{id_of(self.root)}-{self.id}')
        drop(home)
        os.makedirs(home, mode=0o700)
        os.makedirs(os.path.join(home, 'scratch'))
        left = []
        for side in ('before', 'after'):
            to, at = os.path.join(home, side), self.before if side == 'before' else self.after or self.before
            if at == EMPTY_TREE:
                os.makedirs(to)
                continue
            git(self.root, 'clone', '-q', '--shared', '--no-checkout', self.root, to)
            git(to, 'remote', 'remove', 'origin')
            git(to, '-c', 'advice.detachedHead=false', '-c', f'core.hooksPath={os.devnull}', 'checkout', '-q', at)
            for path in git(to, 'ls-files', '-z').split('\0'):
                if path and private(path) and os.path.lexists(os.path.join(to, path)):
                    os.remove(os.path.join(to, path))
                    left += [path] if path not in left else []
            if side == 'after' and self.after is None:
                for one in self.files:
                    source, target = os.path.join(self.root, one['path']), os.path.join(to, one['path'])
                    if one['was'] and one['was'] != one['path'] and os.path.lexists(os.path.join(to, one['was'])):
                        os.remove(os.path.join(to, one['was']))
                    if not os.path.lexists(source):
                        if os.path.lexists(target):
                            os.remove(target)
                    elif private(source) or os.path.islink(source) or not os.path.isfile(source) or os.path.getsize(source) > BIG:
                        left += [one['path']] if one['path'] not in left else []
                    else:
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        shutil.copy2(source, target)
        return {'before': os.path.join(home, 'before'), 'after': os.path.join(home, 'after'), 'scratch': os.path.join(home, 'scratch'), **({'not_copied': left[:40]} if left else {})}

    def facts(self) -> dict:
        files = [{key: value for key, value in one.items() if value is not False and value is not None and not (key == 'was' and value == one['path'])} for one in self.files]
        folders: dict = {}
        for one in files if len(files) > 150 else []:
            folder = folders.setdefault(os.path.dirname(one['path']) or '.', {'files': 0, 'add': 0, 'del': 0})
            folder['files'] += 1
            folder['add'] += one['add']
            folder['del'] += one['del']
        listed = git(self.root, 'ls-files').splitlines()
        tests = [path for path in listed if re.search(r'(^|/)(tests?|__tests__|spec|e2e)/|[._-](test|spec)\.|(^|/)test_', path)]
        return {
            'change': self.id, 'before': self.before[:12], 'after': (self.after or 'the files as they are now, not committed')[:40], 'commits': self.commits(),
            'total': {'files': len(files), 'add': sum(one['add'] for one in files), 'del': sum(one['del'] for one in files)},
            **({'folders': folders} if folders else {'files': files}),
            'mentioned_in': self.mentions(), 'test_files': {'count': len(tests), 'some': tests[:25]},
            'copies': self.copies(), 'rows': notes_of(id_of(self.root))['rows'],
            'recent_commits': git(self.root, 'log', '-n', '8', '--format=%h %cs %s').splitlines(),
        }


# ---------- the page ----------

def folder(project: str) -> str:
    return os.path.join(HOME, 'changes', project)


LISTED: dict = {}  # the open page asks every few seconds: a page is read again only after it was written again


def pages(project: str) -> list:
    base, out = folder(project), []
    for name in os.listdir(base) if os.path.isdir(base) else []:
        if name.endswith('.json'):
            path = os.path.join(base, name)
            stamp = os.stat(path).st_mtime_ns
            if LISTED.get(path, (0,))[0] != stamp:
                page = load(path, None)
                LISTED[path] = (stamp, page and {'id': page['id'], 'title': page['title'], 'row': page.get('row', ''), 'at': page['written'], 'files': [file['path'] for file in page['files']]})
            if LISTED[path][1]:
                out.append(LISTED[path][1])
    return sorted(out, key=lambda one: -one['at'])


def page_of(root: str, change: str):
    if not re.fullmatch(r'[a-z0-9-]{6,40}', change):
        return None
    page = load(os.path.join(folder(id_of(root)), change + '.json'), None)
    if page and page['id'].startswith('now-'):
        try:
            page['moved'] = Change(root, 'uncommitted').id != page['id']
        except (Refused, OSError, subprocess.SubprocessError):
            page['moved'] = True
    return page


def words(one: dict, key: str, where: str, most: int, need: bool = True) -> str:
    text = one.get(key) or ''
    if not isinstance(text, str) or (need and not text.strip()):
        raise Refused(f'{where} needs "{key}" as text')
    if len(text) > most:
        raise Refused(f'{where}: "{key}" is {len(text)} characters long, the most is {most}')
    return text.strip()


def write(root: str, ref: str, given: dict) -> dict:
    """Checks what the AI wrote against git, adds the facts, and keeps the page."""
    change, project = Change(root, ref), id_of(root)
    if not isinstance(given, dict):
        raise Refused('The page must be a JSON object')
    home, shots = os.path.join(folder(project), change.id), []

    def media(paths, where: str) -> list:
        out = []
        for path in paths or []:
            full = os.path.realpath(os.path.join(root, os.path.expanduser(str(path))))
            if not full.lower().endswith(MEDIA) or not os.path.isfile(full):
                raise Refused(f'{where}: {path} is not a picture or film that exists')
            shots.append(full)
            out.append({'n': len(shots) - 1, 'film': full.lower().endswith(('.mp4', '.webm', '.mov'))})
        return out

    def code(refs, where: str) -> list:
        out = []
        for one in refs or []:
            side = one.get('side', 'after')
            text = change.text(str(one.get('file')), side)
            if text is None:
                raise Refused(f"{where}: {one.get('file')} cannot be quoted from the project {side} the change")
            lines, first, last = text.splitlines(), one.get('from', 1), one.get('to', one.get('from', 1))
            if not (isinstance(first, int) and isinstance(last, int) and 1 <= first <= last <= len(lines) and last - first < 60):
                raise Refused(f"{where}: {one['file']} has {len(lines)} lines; quote at most 60 of them, not {first} to {last}")
            out.append({'file': one['file'], 'from': first, 'side': side, 'text': '\n'.join(lines[first - 1:last])})
        return out

    def checked(one: dict, where: str) -> dict:
        level = one.get('checked')
        if level not in CHECKED:
            raise Refused(f'{where} needs "checked": "run", "fake" or "none"')
        return {'checked': level, 'how': words(one, 'how', f'{where} is called checked, so it', 500, level != 'none')}

    shows = []
    for n, one in enumerate(given.get('shows') or [], 1):
        where = f'shows {n}'
        shows.append({'name': words(one, 'name', where, 60, False), 'before': words(one, 'before', where, 400), 'after': words(one, 'after', where, 400),
                      'before_pics': media(one.get('before_pics'), where), 'after_pics': media(one.get('after_pics'), where), **checked(one, where)})
    if not shows:
        raise Refused('"shows" is empty: say at least one thing that is different for the person who uses it, or that nothing is')

    placed, blocks = {}, []
    for n, one in enumerate(given.get('blocks') or [], 1):
        where, globs = f'blocks {n}', one.get('files') or []
        mine = [file for file in change.files if file['path'] not in placed and any(fnmatch.fnmatch(file['path'], glob) for glob in globs)]
        if globs and not mine:
            raise Refused(f"{where} ({one.get('name')}): none of the changed files match {globs}. Leave \"files\" out for a part that was not changed")
        placed.update({file['path']: one.get('id') for file in mine})
        blocks.append({'id': str(one.get('id') or n), 'name': words(one, 'name', where, 40), 'note': words(one, 'note', where, 80, False),
                       'state': 'changed' if mine else 'reached' if one.get('reached') else 'same',
                       'add': sum(file['add'] for file in mine), 'del': sum(file['del'] for file in mine)})
    missing = [file['path'] for file in change.files if file['path'] not in placed]
    if missing:
        raise Refused(f"{len(missing)} changed files are in no block: {', '.join(missing[:12])}")
    ids = [one['id'] for one in blocks]
    links = [[str(end) for end in pair] for pair in given.get('links') or []]
    if len(set(ids)) != len(ids) or any(len(pair) != 2 or pair[0] == pair[1] or not set(pair) <= set(ids) for pair in links):
        raise Refused(f'Each block needs its own id, and links join two of them: {ids}')

    def points(key: str) -> list:
        return [{'title': words(one, 'title', f'{key} {n}', 80), 'text': words(one, 'text', f'{key} {n}', 500), 'code': code(one.get('code'), f'{key} {n}'),
                 **checked(one, f'{key} {n}')} for n, one in enumerate(given.get(key) or [], 1)]

    undo = given.get('undo') or {}
    row = given.get('row') or ''
    if row and row not in {one['id'] for one in notes_of(project)['rows']}:
        raise Refused(f'There is no row "{row}"')
    patches = change.patches()
    page = {
        'id': change.id, 'title': words(given, 'title', 'The page', 60), 'why': words(given, 'why', 'The page', 400), 'row': row, 'written': int(time.time()),
        'name': os.path.basename(root), 'shows': shows, 'blocks': blocks, 'links': links, 'watch': points('watch'), 'questions': points('questions'),
        'undo': {'text': words(undo, 'text', 'undo', 400), 'command': words(undo, 'command', 'undo', 200, False), **checked(undo, 'undo')},
        'commits': [{key: one[key] for key in ('id', 'at', 'title')} for one in change.commits()],
        'files': [{'path': one['path'], 'was': one['was'] if one['was'] != one['path'] else None, 'binary': one['binary'], 'add': one['add'], 'del': one['del'], 'block': placed[one['path']], 'patch': patches.get(one['path'], '')[:PATCH],
                   'cut': len(patches.get(one['path'], '')) > PATCH} for one in change.files[:400]],
        'total': {'files': len(change.files), 'add': sum(one['add'] for one in change.files), 'del': sum(one['del'] for one in change.files)},
    }
    fresh = home + '.new'
    drop(fresh)
    os.makedirs(fresh, mode=0o700)
    page['shots'] = []
    for n, path in enumerate(shots):
        name = f'{n}{os.path.splitext(path)[1].lower()}'
        shutil.copyfile(path, os.path.join(fresh, name))
        page['shots'].append(name)
    drop(home)
    os.replace(fresh, home)
    save(home + '.json', page)
    return page


def shot(root: str, change: str, number: str):
    page = load(os.path.join(folder(id_of(root)), change + '.json'), None) if re.fullmatch(r'[a-z0-9-]{6,40}', change) else None
    if page and number.isdigit() and int(number) < len(page['shots']):
        return os.path.join(folder(id_of(root)), change, page['shots'][int(number)])
    return None
