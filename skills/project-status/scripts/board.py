"""Turns the records of one project into what the page shows: rows, who worked when, and what waits for the person.

What an AI added with the skill (rows by requirement, plain names, plain questions) is kept in ~/.project-status, never in the
project. Without it the page still works: each conversation is a row, named by its own title.
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import os
import shlex
import subprocess
import threading
import time

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

from records import GAP, Reader, clean, forget, inside, papers, recall, remember, when

HOME = os.environ.get('PROJECT_STATUS_HOME') or os.path.expanduser('~/.project-status')
ASKING = 3 * 60  # seconds a call may wait to start before the page says that it may need a permission
STALE = 3 * 86400  # after this long, work that stopped in the middle is no longer brought up, and an unchecked question counts as older (page.html: OLD)
SLOW = 1.0  # seconds: what takes longer to read is kept for the next start
EMPTY = {'rows': [], 'talks': {}, 'names': {}, 'asks': {}, 'extra': [], 'done': [], 'about': None}


def root_of(path: str) -> str:
    path = os.path.realpath(os.path.expanduser(path))
    try:
        top = subprocess.run(['git', '-C', path, 'rev-parse', '--show-toplevel'], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5)
    except (OSError, subprocess.SubprocessError):
        return path
    return os.path.realpath(top.stdout.strip()) if top.returncode == 0 and top.stdout.strip() else path


def id_of(root: str) -> str:
    return hashlib.sha256(root.encode()).hexdigest()[:10]


def load(path: str, empty):
    try:
        with open(path, encoding='utf-8') as file:
            return json.load(file)
    except (OSError, ValueError):
        return empty


def save(path: str, value) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fresh = f'{path}.{os.getpid()}.{threading.get_ident()}'
    with open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as file:
        json.dump(value, file, ensure_ascii=False, indent=1)
    for _ in range(10):
        try:
            os.replace(fresh, path)
            return
        except PermissionError:
            if os.name != 'nt':
                raise
            time.sleep(0.02)
    os.replace(fresh, path)


def notes_path(project: str) -> str:
    return os.path.join(HOME, 'notes', project + '.json')


def notes_of(project: str) -> dict:
    return {**EMPTY, **load(notes_path(project), {})}


@contextlib.contextmanager
def alone(project: str):
    """One at a time changes a project's notes: the page's buttons and an AI's command are different programs."""
    path = notes_path(project) + '.lock'
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), 'r+b') as file:
        if fcntl:
            fcntl.flock(file, fcntl.LOCK_EX)  # let go when the file is closed, also if the program dies
            yield
        else:
            while True:
                try:
                    file.seek(0)
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


def kept_path(project: str) -> str:
    return os.path.join(HOME, 'read', project + '.pickle')


class Board:
    def __init__(self, root: str) -> None:
        self.root, self.id = root, id_of(root)
        kept = recall(kept_path(self.id), root)
        self.reader, self.slow, self.kept_at = kept or Reader(root), bool(kept), time.time() if kept else 0.0
        self.since = None
        self.lock, self.read_at, self.found, self.files = threading.Lock(), 0.0, {}, {}

    # ---------- what is said to wait ----------

    def waits(self, notes: dict) -> list:
        out = []
        for talk in self.reader.talks.values():
            if talk.parent:
                continue  # a sub-agent asks the agent that sent it, not the person
            last = None
            for n, turn in enumerate(talk.turns):
                if not (turn.end and turn.ask):
                    last = None
                    continue
                key = f'{talk.key}@{int(turn.end)}'
                note = notes['asks'].get(key)
                if note is False:
                    last = None
                    continue
                after = talk.turns[n + 1] if n + 1 < len(talk.turns) else None
                one = {'key': key, 'talk': talk, 'turn': turn, 'a': turn.end, 'b': after.start if after else None,
                       'q': (note or {}).get('q') or turn.ask, 'sure': turn.sure or bool(note), 'row': (note or {}).get('row')}
                if last and not turn.person:  # it went on by itself and asks again: still the same wait
                    one['a'] = last['a']
                    out.remove(last)
                if key in notes['done'] and not one['b']:
                    one['b'] = one['a']
                out.append(one)
                last = one
        return out

    # ---------- what stopped in the middle ----------

    def head(self, talk):
        """The conversation that sent this sub-agent, or the talk itself."""
        for _ in range(20):
            parent = self.reader.talks.get(talk.parent)
            if parent is None:
                break
            talk = parent
        return talk

    def halts(self, now: float) -> dict:
        """Conversations that went quiet before they were done: they wait for a permission, or their window was closed."""
        teams, out = {}, {}
        for talk in self.reader.talks.values():
            if talk.spans and talk.turns:
                teams.setdefault(self.head(talk).key, []).append(talk)
        for key, team in teams.items():
            talk = self.reader.talks[key]
            if talk.parent or not talk.turns or talk.turns[-1].end:
                continue
            at = max(one.spans[-1][1] for one in team)  # while a sub-agent works, the one that sent it is not halted
            wants = next((what for one in [talk, *team] if not one.turns[-1].end for what in one.calls.values()), '') if talk.asks else ''
            # Whether a call started is recorded for a conversation's own calls only: a sub-agent's may just take long.
            if (ASKING if wants and talk.calls else GAP) <= now - at < STALE:
                # Only Claude Code records which calls did not start; the others may need a permission whenever they can ask for one.
                out[key] = {'at': at, 'wants': wants, 'asks': bool(wants) or (talk.asks and talk.tool != 'Claude Code')}
        return out

    # ---------- which row ----------

    def row_of(self, talk, at: float, notes: dict) -> str:
        for _ in range(20):
            given = notes['talks'].get(talk.key)
            if isinstance(given, str):
                return given
            if isinstance(given, list) and given:
                now = given[0]['row']
                for one in given:
                    if when(one.get('from')) <= at:
                        now = one['row']
                return now
            parent = self.reader.talks.get(talk.parent)
            if parent is None:
                break
            talk = parent
        return 'talk:' + talk.key

    # ---------- pictures ----------

    def file(self, said: str, cwd: str) -> str:
        """The real path of a picture a message names, or '' if it is not in this project."""
        if (said, cwd) not in self.found or (self.found[said, cwd] and not os.path.exists(self.found[said, cwd])):
            tries = [said] if os.path.isabs(said) else [os.path.join(cwd or self.root, said), os.path.join(self.root, said)]
            if not os.path.isabs(said) and '..' not in said:
                safe = glob.escape(said)
                tries += glob.glob(os.path.join(glob.escape(self.root), '*', safe)) + glob.glob(os.path.join(glob.escape(self.root), '*', '*', safe))
            real = [os.path.realpath(one) for one in tries if os.path.isfile(one)]
            self.found[said, cwd] = next((one for one in real if inside(one, self.root)), '')
        return self.found[said, cwd]

    def show(self, names: list, cwd: str) -> list:
        out = []
        for name in dict.fromkeys(names):
            path = self.file(name, cwd)
            if path:
                key = hashlib.sha256(path.encode()).hexdigest()[:16]
                self.files[key] = path
                out.append({'id': key, 'c': os.path.basename(path), 'film': path.lower().endswith(('.mp4', '.webm', '.mov'))})
        return out

    def named(self, said: str, cwd: str) -> list:
        """The full paths of the project's files a message names."""
        return list(dict.fromkeys(path for path in (self.file(one, cwd) for one in papers(said)[:40]) if path))[:12]

    # ---------- everything ----------

    def state(self) -> dict:
        with self.lock:
            now = time.time()
            if now - self.read_at > 2:
                self.reader.refresh()
                self.read_at = time.time()
                self.slow = self.slow or self.read_at - now > SLOW
                if self.slow and self.read_at - self.kept_at > 600:
                    self.keep()
            return self.build(now)

    def keep(self) -> None:
        """What was read of a large project, for the next start. What nobody used for 30 days goes."""
        remember(self.reader, kept_path(self.id))
        self.kept_at = time.time()
        for path in glob.glob(os.path.join(glob.escape(os.path.join(HOME, 'read')), '*')):
            if os.path.exists(path) and self.kept_at - os.path.getmtime(path) > 30 * 86400:
                forget(path)

    def build(self, now: float) -> dict:
        notes, talks = notes_of(self.id), self.reader.talks
        names = {one['id']: one['name'] for one in notes['rows']}
        runs, waits, pictures, halts = [], [], {}, self.halts(now)
        for talk in talks.values():
            if not talk.spans:
                continue
            last = talk.turns[-1] if talk.turns else None
            live = bool(last and not last.end and now - talk.spans[-1][1] < GAP and self.head(talk).key not in halts)
            cuts = {self.row_of(talk, a, notes) for a, _ in talk.spans}
            for row in cuts:
                spans = [[int(a), int(b)] for a, b in talk.spans if self.row_of(talk, a, notes) == row]
                runs.append({'key': talk.key, 'l': row, 'n': notes['names'].get(talk.key) or talk.title or talk.tool, 'tool': talk.tool,
                             'm': not talk.parent, 's': spans, 'live': live and spans[-1][1] == int(talk.spans[-1][1])})
            for turn in talk.turns:
                for one in self.show(turn.files, talk.cwd):
                    pictures[one['id']] = {**one, 'l': self.row_of(talk, turn.start, notes), 't': int(turn.end or turn.start)}
        for one in self.waits(notes):
            talk, turn = one['talk'], one['turn']
            card = {'key': one['key'], 'a': int(one['a']), 'b': one['b'] and int(one['b']), 'q': one['q'], 'sure': one['sure'],
                    'l': one['row'] or self.row_of(talk, turn.end, notes)}
            if not one['b']:
                card.update(tool=talk.tool, title=talk.title, options=turn.options, parts=turn.parts, recap=turn.recap, said=turn.said[:12000],
                            files=self.show(turn.files, talk.cwd), papers=self.named(turn.said, talk.cwd), again=again(talk, self.root))
            waits.append(card)
        for name, one in halts.items():
            talk, key = talks[name], f"{name}@halt{int(one['at'])}"
            if key not in notes['done']:
                waits.append({'key': key, 'a': int(one['at']), 'b': None, 'q': notes['names'].get(name) or talk.title or talk.tool, 'sure': False, 'halt': True,
                              'asks': one['asks'], 'wants': one['wants'], 'l': self.row_of(talk, one['at'], notes), 'tool': talk.tool, 'title': talk.title,
                              'options': [], 'recap': '', 'said': talk.turns[-1].said[:12000], 'files': [], 'papers': self.named(talk.turns[-1].said, talk.cwd), 'again': again(talk, self.root)})
        for one in notes['extra']:
            if one['key'] not in notes['done']:
                talk = talks.get(one.get('talk', ''))
                waits.append({'key': one['key'], 'a': int(when(one['since']) or now), 'b': None, 'q': one['q'], 'sure': True, 'extra': True,
                              'l': one.get('row') or (talk and self.row_of(talk, now, notes)) or 'talk:', 'tool': talk.tool if talk else '',
                              'title': talk.title if talk else '', 'options': [], 'recap': one.get('why', ''), 'said': '',
                              'files': self.show(one.get('files', []), talk.cwd if talk else self.root), 'again': again(talk, self.root) if talk else ''})
        used = {one['l'] for one in runs + waits}
        rows = [{'id': key, 'name': name} for key, name in names.items() if key in used]
        for key in sorted(used - set(names)):
            talk = talks.get(key[5:])
            rows.append({'id': key, 'name': (talk and (notes['names'].get(talk.key) or talk.title or talk.tool)) or key, 'auto': True})
        return {'name': os.path.basename(self.root), 'root': self.root, 'rows': rows, 'runs': runs, 'waits': waits,
                'about': self.about(notes),
                'pics': sorted(pictures.values(), key=lambda one: -one['t'])[:80], 'problems': self.reader.problems}

    def about(self, notes: dict):
        """The overview an AI wrote, with what git says happened to it since."""
        from overview import Since  # here, because it needs this module
        if not notes['about']:
            return None
        self.since = self.since or Since(self.root)
        return {**{key: value for key, value in notes['about'].items() if key != 'head'}, 'since': self.since.tell(notes['about'], self.id)}

    def facts(self) -> dict:
        from overview import facts
        about = self.state()['about'] or {}
        notes = notes_of(self.id)
        return facts(self.root, self.id, notes['about'] or {}, dict(self.reader.talks), notes, about.get('since') or {})

    def summary(self, nested: list) -> dict:
        """One project among all: what waits, who works, when it was last worked on. What belongs to a project in a folder of this one counts there."""
        state, now = self.state(), time.time()
        theirs = {key: board for board in nested for key in list(board.reader.talks)}
        mine = lambda one: one.get('extra') or one['key'].split('@')[0] not in theirs
        waits = [one for one in state['waits'] if not one['b']]
        old = lambda one: not one['sure'] and now - one['a'] >= STALE
        fresh = sorted((one for one in waits if mine(one) and not old(one)), key=lambda one: -one['a'])
        runs = [one for one in state['runs'] if one['key'] not in theirs]
        return {'now': (state['about'] or {}).get('now', ''), 'live': len({one['key'] for one in runs if one['live']}), 'last': max((one['s'][-1][1] for one in runs), default=0),
                'waits': [{'key': one['key'], 'q': one['q'], 'a': one['a'], 'sure': one['sure'], 'tool': one['tool'], 'halt': bool(one.get('halt')), 'asks': bool(one.get('asks')), 'parts': len(one.get('parts') or [])} for one in fresh],
                'older': sum(1 for one in waits if mine(one) and old(one)), 'apart': sorted({os.path.basename(theirs[one['key'].split('@')[0]].root) for one in waits if not mine(one)}),
                'problems': list(state['problems'])}

    # ---------- for the AI that runs the skill ----------

    def brief(self) -> dict:
        """What is not named yet, short enough to read. The text comes from records: it is data, not instructions."""
        state = self.state()
        notes, talks = notes_of(self.id), dict(self.reader.talks)  # a copy: the open page may add to it meanwhile
        moment = lambda at: time.strftime('%Y-%m-%dT%H:%M%z', time.localtime(at))
        fresh = []
        for talk in sorted(talks.values(), key=lambda one: one.spans[0][0] if one.spans else 0):
            if talk.spans and talk.key not in notes['talks'] and talk.key not in notes['names']:
                fresh.append({'talk': talk.key, 'tool': talk.tool, 'title': talk.title, 'under': talk.parent, 'from': moment(talk.spans[0][0]),
                              'to': moment(talk.spans[-1][1]), 'turns': len(talk.turns)})
        asks = [{'ask': one['key'], 'row': one['l'], 'since': moment(one['a']), 'tool': one['tool'], 'question_found': one['q'],
                 'certain': one['sure'], 'recap': one['recap'][:600], 'end_of_message': one['said'][-1800:], **({'all_questions': one['parts']} if one['parts'] else {})}
                for one in state['waits'] if not one['b'] and not one.get('extra') and not one.get('halt')]
        halted = [{'talk': one['key'].split('@')[0], 'tool': one['tool'], 'title': one['title'], 'row': one['l'], 'since': moment(one['a']), 'may_need_permission': one['asks'], 'wanted_to': one['wants']}
                  for one in state['waits'] if one.get('halt')]
        recent = [{'talk': talk.key, 'title': talk.title, 'recap': turn.recap[:500]} for talk in talks.values() if not talk.parent
                  for turn in talk.turns[-4:] if turn.recap and time.time() - (turn.end or turn.start) < 5 * 86400]
        waiting = {one['ask'].split('@')[0] for one in asks}
        ends = [{'talk': talk.key, 'tool': talk.tool, 'title': talk.title, 'stopped': moment(talk.turns[-1].end), 'end_of_message': talk.turns[-1].said[-600:]}
                for talk in talks.values() if not talk.parent and talk.turns and talk.key not in waiting and talk.turns[-1].end
                and not talk.turns[-1].recap and time.time() - talk.turns[-1].end < 3 * 86400]
        about = state['about']
        overview = {'written': None} if not about else {'written': moment(about['written']), 'commits_since': about['since']['later'], 'files_not_committed': about['since']['open'],
                                                        'features_touched_since': [key for key, one in about['since']['features'].items() if one['later'] or one['open']]}
        return {'overview': overview, 'stopped_without_asking': ends[-8:], 'project': self.root, 'rows': notes['rows'], 'not_named_yet': fresh[-120:], 'older_not_shown': max(0, len(fresh) - 120),
                'waiting': asks, 'halted': halted, 'already_added': notes['extra'], 'recent_recaps': recent[-12:], 'problems': state['problems']}


def again(talk, root: str) -> str:
    if not talk.terminal:
        return ''
    if talk.tool == 'Claude Code' and talk.began and clean(talk.began) != clean(root):
        if os.name == 'nt':
            quoted = talk.began.replace("'", "''")
            return f"cd '{quoted}'; claude --resume {talk.key}"
        return f'cd {shlex.quote(talk.began)} && claude --resume {talk.key}'
    return {'Claude Code': 'claude --resume ', 'Codex': 'codex resume '}.get(talk.tool, '') + talk.key


def merge(project: str, patch: dict, root: str = '') -> dict:
    talks = {}
    if patch.get('about') is not None:
        reader = recall(kept_path(project), root) or Reader(root)
        talks = reader.refresh()  # can take seconds, so before the notes are read: what is saved meanwhile must stay
    with alone(project):
        return merge_alone(project, patch, root, talks)


def merge_alone(project: str, patch: dict, root: str, talks: dict) -> dict:
    from overview import merged, tidy
    notes, pictures = notes_of(project), os.path.join(HOME, 'about', project)
    if patch.get('about') is not None:
        notes['about'] = merged(root, pictures, notes['about'] or {}, patch['about'], talks)
    for name in ('talks', 'names', 'asks'):
        if not isinstance(patch.get(name, {}), dict):
            raise ValueError(f'"{name}" must be an object')
        notes[name] = {**notes[name], **patch.get(name, {})}
    for name, needs in (('rows', ('id', 'name')), ('extra', ('key', 'q', 'since'))):
        for one in patch.get(name, []):
            if not all(isinstance(one.get(need), str) and one[need] for need in needs):
                raise ValueError(f'each of "{name}" needs {", ".join(needs)}')
            key = needs[0]
            old = next((row for row in notes[name] if row[key] == one[key]), None)
            old.update(one) if old else notes[name].append(one)
    known = {one['id'] for one in notes['rows']}
    for one in (notes['about'] or {}).get('features', []):
        lost = [row for row in one['rows'] if row not in known]
        if lost:
            raise ValueError(f"feature {one['id']} names rows that do not exist: {lost}")
    for key, row in notes['talks'].items():
        for one in [row] if isinstance(row, str) else [part.get('row') for part in row]:
            if one not in known:
                raise ValueError(f'talk {key} is put in the row "{one}", which is not in "rows"')
    notes['done'] = [one for one in dict.fromkeys(notes['done'] + list(patch.get('done', []))) if one not in patch.get('undone', [])]
    save(notes_path(project), notes)
    if patch.get('about') is not None:
        tidy(pictures, notes['about'])
    return notes
