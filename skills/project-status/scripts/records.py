"""Reads the conversation records Claude Code, Codex and Antigravity keep on this computer. It never writes to them.

Each tool has its own reader, so a changed format in one leaves the others working. All give the same thing: `Talk`s
(a conversation or a sub-agent) with the times something happened, and `Turn`s (from being asked to stopping).
Only new lines are read on each call to `Reader.refresh`.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import pickle
import re
import sqlite3
import sys
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime

from asking import question

GAP = 15 * 60  # seconds without anything happening after which an agent counts as stopped
MEDIA = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.mp4', '.webm', '.mov')


@dataclass
class Turn:
    start: float
    person: bool  # started by the person, not by another agent or a finished task
    said: str = ''
    ask: str = ''
    sure: bool = False  # the tool itself recorded that it asks; otherwise it is read from the text
    options: list = field(default_factory=list)
    parts: list = field(default_factory=list)  # when it asks several things at once: each question with its options
    recap: str = ''
    end: float = 0.0  # 0 while it goes on
    recorded: bool = False  # the tool recorded how the turn ended
    files: list = field(default_factory=list)


@dataclass
class Talk:
    key: str
    tool: str
    cwd: str = ''
    began: str = ''  # the folder it was opened in; Claude Code only continues it from there
    title: str = ''
    parent: str = ''
    terminal: bool = False
    spans: list = field(default_factory=list)
    turns: list = field(default_factory=list)
    named: int = 0  # how good the title is: 0 none, 1 first message, 2 made by the tool, 3 given by the person
    pending: dict = field(default_factory=dict)
    heard: list = field(default_factory=list)  # what the person said: (when, text)
    asks: bool = True  # it may stop for a permission; False when the person switched that off
    calls: dict = field(default_factory=dict)  # what it wants to do and has not started: it may wait for a permission
    started: set = field(default_factory=set)

    def hear(self, at: float, text: str) -> None:
        text = re.sub(r'</?USER_REQUEST>|<ADDITIONAL_METADATA>.*', '', text or '', flags=re.S).strip()
        if text:
            self.heard.append((at, text[:4000]))

    def beat(self, at: float) -> None:
        if self.spans and at - self.spans[-1][1] <= GAP:
            self.spans[-1][1] = max(at, self.spans[-1][1])
        elif not self.spans or at > self.spans[-1][1]:
            self.spans.append([at, at])

    def name(self, title: str, rank: int) -> None:
        title = re.sub(r'\s+', ' ', title or '').strip()
        if title and rank >= self.named:
            self.title, self.named = title[:120], rank

    def begin(self, at: float, person: bool) -> None:
        if self.turns and not self.turns[-1].end:
            self.finish(self.turns[-1].start if not self.spans else self.spans[-1][1])
        self.turns.append(Turn(at, person))
        self.calls.clear()

    def finish(self, at: float) -> None:
        if not self.turns:
            return
        turn = self.turns[-1]
        turn.end = at
        self.calls.clear()
        if not turn.recorded:
            turn.ask, asks = question(turn.said)
            turn.sure = False
            if not asks:
                turn.ask = ''


def when(text) -> float:
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


def clean(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def inside(path: str, root: str) -> bool:
    if not path or not root:
        return False
    path, root = clean(path), clean(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def from_uri(uri: str) -> str:
    path = re.sub(r'^file://(?:localhost)?(?:/(?=[A-Za-z]:))?', '', urllib.parse.unquote(uri))
    return os.path.normpath(path) if path else ''


def mentioned(text: str) -> list:
    """Pictures and films a message links to."""
    found = re.findall(r'\]\(<?([^)>\n]+)>?\)', text) + re.findall(r'`([^`\n]+)`', text)
    return [urllib.parse.unquote(one.strip()) for one in found if one.strip().lower().endswith(MEDIA)]


def papers(text: str) -> list:
    """Other files a message names: what it links to, and names with an ending between backticks. Without a line number."""
    found = re.findall(r'\]\(<?([^)>\n]+)>?\)', text) + re.findall(r'`([^`\n]{1,200}\.\w{1,8}(?::\d+(?:-\d+)?)?)`', text)
    names = [re.sub(r'(:\d+(-\d+)?|#.*)$', '', urllib.parse.unquote(one.strip())) for one in found if '://' not in one]
    return [one for one in dict.fromkeys(names) if one and not one.lower().endswith(MEDIA)]


def texts(content) -> str:
    if isinstance(content, str):
        return content
    return '\n'.join(x.get('text', '') for x in content or [] if isinstance(x, dict) and x.get('type') == 'text')


def asked(given: dict) -> list:
    """The questions a tool recorded, each with its options."""
    return [(one.get('question') or one.get('title') or '?', [x if isinstance(x, str) else x.get('label', '') for x in one.get('options') or [] if isinstance(x, (str, dict))])
            for one in given.get('questions') or [] if isinstance(one, dict)]


class Tool:
    """Counts records it could not make sense of: a few are skipped, many mean the tool changed its format."""

    tool = ''
    good = bad = 0

    def safely(self, act, *given) -> None:
        try:
            act(*given)
            self.good += 1
        except (AttributeError, KeyError, TypeError, ValueError, IndexError):
            self.bad += 1

    def trouble(self) -> str:
        return f'{self.bad} of {self.good + self.bad} records were not understood' if self.bad > 5 and self.bad > self.good * 0.2 else ''


class Lines:
    """New complete lines of a growing file."""

    def __init__(self, path: str) -> None:
        self.path, self.at = path, 0

    def __iter__(self):
        if os.path.getsize(self.path) <= self.at:
            return
        with open(self.path, 'rb') as file:
            file.seek(self.at)
            for line in file:
                if not line.endswith(b'\n'):
                    break
                self.at += len(line)
                yield line


class Claude(Tool):
    tool = 'Claude Code'

    def __init__(self, root: str) -> None:
        self.root, self.files, self.seen = root, {}, set()
        home = os.environ.get('CLAUDE_CONFIG_DIR') or os.path.expanduser('~/.claude')
        slug = lambda path: os.path.join(home, 'projects', re.sub(r'[^A-Za-z0-9]', '-', path))
        self.where = slug(root) + '*'
        # Many people open Claude Code in a folder above the project and let it go in there.
        self.above, self.scanned, self.apart, self.steps = [], {}, {}, {}
        folder, top = os.path.dirname(root), os.path.expanduser('~')
        while inside(folder, top):
            self.above.append(slug(folder))
            parent = os.path.dirname(folder)
            if parent == folder:
                break
            folder = parent

    def names_it(self, path: str) -> bool:
        """Whether the file has this project's path in it. A quick look, so that other work in those folders is not read line by line."""
        forms = {self.root, os.path.normpath(self.root), self.root.replace('\\', '/')}
        sought = [json.dumps(one, ensure_ascii=False)[1:-1].encode() for one in forms]
        if os.name == 'nt':
            sought = [one.lower() for one in sought]
        width = max(len(one) for one in sought)
        at, size = self.scanned.get(path, 0), os.path.getsize(path)
        if at == size:
            return False
        with open(path, 'rb') as file:
            file.seek(max(0, at - width))
            rest = b''
            while True:
                part = file.read(1 << 22)
                if not part:
                    break
                chunk = (rest + part).lower() if os.name == 'nt' else rest + part
                if any(one in chunk for one in sought):
                    return True
                rest = part[-width:]
        self.scanned[path] = size
        return False

    def read_above(self, talks: dict) -> None:
        """Conversations from the folders above: one counts when at least a quarter of it took place inside the project."""
        found = [path for one in self.above for path in glob.glob(os.path.join(glob.escape(one), '*.jsonl')) + glob.glob(os.path.join(glob.escape(one), '*', 'subagents', '**', '*.jsonl'), recursive=True)]
        for path in sorted((one for one in found if one not in self.files), key=born):
            if time.time() - os.path.getmtime(path) < 120 * 86400 and self.names_it(path):
                self.files[path] = Lines(path)
        for path, lines in self.files.items():
            if any(inside(path, one) for one in self.above) and os.path.exists(path):
                self.one(path, lines, self.apart, True)
        for name, talk in self.apart.items():
            here, all_ = self.steps.get(name, (0, 0))
            if name not in talks and here >= 5 and here * 4 >= all_:
                talks[name] = talk
        for name, talk in self.apart.items():
            if talk.parent in talks and name not in talks:
                talks[name] = talk

    def read(self, talks: dict) -> None:
        self.read_above(talks)
        paths = glob.glob(os.path.join(self.where, '*.jsonl')) + glob.glob(os.path.join(self.where, '*', 'subagents', '**', '*.jsonl'), recursive=True)
        for path in sorted((one for one in paths if one not in self.files), key=born):
            self.files[path] = Lines(path)
        for path, lines in self.files.items():
            if os.path.exists(path) and not any(inside(path, one) for one in self.above):
                self.one(path, lines, talks)

    def one(self, path: str, lines: Lines, talks: dict, above: bool = False) -> None:
        name = os.path.basename(path)[:-6]
        parts = os.path.normpath(path).split(os.sep)[:-1]
        at = len(parts) - 1 - parts[::-1].index('subagents') if 'subagents' in parts else -1
        parent = parts[at - 1] if at > 0 else ''
        talk = talks.get(name)
        for raw in lines:
            if b'"type":"user"' in raw or b'"type":"assistant"' in raw or b'-title"' in raw or b'"away_summary"' in raw or b'"type":"call-started"' in raw:
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
            else:
                continue
            if row.get('type') == 'call-started':  # written once a call is allowed and runs, sometimes before the call itself
                if talk:
                    talk.started.add(row.get('toolUseId'))
                    talk.calls.pop(row.get('toolUseId'), None)
                continue
            if talk is None:
                if row.get('cwd') and not inside(row['cwd'], self.root) and not (above and inside(self.root, row['cwd'])):
                    return  # a folder whose name only looks like this project's
                talk = talks[name] = Talk(name, self.tool, parent=parent)
                if parent:
                    talk.name(describe(path), 2)
            if above and row.get('cwd'):
                here, all_ = self.steps.get(name, (0, 0))
                self.steps[name] = here + inside(row['cwd'], self.root), all_ + 1
            talk.cwd = row.get('cwd') or talk.cwd
            talk.began = talk.began or talk.cwd
            if row.get('entrypoint'):
                talk.terminal = row['entrypoint'] == 'cli'
            if row.get('permissionMode'):
                talk.asks = row['permissionMode'] != 'bypassPermissions'
            kind = row.get('type')
            if kind == 'ai-title':
                talk.name(row.get('aiTitle', ''), 2)
            elif kind == 'custom-title':
                talk.name(row.get('customTitle', ''), 3)
            elif row.get('subtype') == 'away_summary':
                if talk.turns and talk.turns[-1].end and row.get('content'):
                    talk.turns[-1].recap = re.sub(r'\s*\([^()]*/config\)\s*$', '', str(row['content']))
            elif kind in ('user', 'assistant') and when(row.get('timestamp')):
                if row.get('uuid') in self.seen:
                    continue  # copied from the conversation this one was forked from
                self.seen.add(row.get('uuid'))
                self.safely(self.user if kind == 'user' else self.agent, talk, row, when(row['timestamp']))

    def user(self, talk: Talk, row: dict, at: float) -> None:
        content = (row.get('message') or {}).get('content')
        results = [x for x in content if isinstance(x, dict) and x.get('type') == 'tool_result'] if isinstance(content, list) else []
        if results:
            for one in results:
                talk.calls.pop(one.get('tool_use_id'), None)
                if talk.pending.pop(one.get('tool_use_id'), None) and talk.turns:
                    turn = talk.turns[-1]  # the person answered a question asked in the middle of a turn
                    talk.turns.append(Turn(at, True, said=turn.said))
                    talk.hear(at, texts(one.get('content')))
            talk.beat(at)
            return
        said = re.sub(r'<system-reminder>.*?</system-reminder>', '', texts(content), flags=re.S).strip()
        if row.get('isMeta') and origin(row) != 'peer':
            return
        if said.startswith('[Request interrupted'):
            if talk.turns:
                talk.turns[-1].recorded = True
                talk.finish(at)
            return
        if not said or said.startswith(('<command-', '<local-command', 'This session is being continued', 'Caveat:')):
            return
        who = origin(row)
        person = who == 'human' or (who is None and not said.startswith('<'))
        talk.begin(at, person)
        talk.beat(at)
        if person:
            talk.hear(at, said)
            talk.name(said, 1 if not talk.title else 0)

    def agent(self, talk: Talk, row: dict, at: float) -> None:
        talk.beat(at)
        if not talk.turns:
            talk.begin(at, False)
        turn, message = talk.turns[-1], row.get('message') or {}
        if turn.end and not message.get('stop_reason') == 'end_turn':
            turn.end = 0.0
        done = message.get('stop_reason') == 'end_turn'
        for part in message.get('content') or []:
            if not isinstance(part, dict):
                continue
            if part.get('type') == 'text' and part['text'].strip():
                turn.said = part['text'].strip()
                turn.files += mentioned(turn.said)
            elif part.get('type') == 'tool_use':
                name, given = part.get('name', ''), part.get('input') or {}
                if name not in ('Agent', 'Task') and part.get('id') not in talk.started:  # those two run as long as the agent they sent
                    talk.calls[part.get('id')] = str(given.get('description') or given.get('command') or given.get('file_path') or name)[:300]
                if name.endswith('__wrap_up'):
                    turn.recorded, turn.sure, done = True, True, True
                    turn.ask, turn.recap = given.get('ask') or '', given.get('recap') or ''
                    turn.options = [x.get('label', '') for x in given.get('actions') or [] if isinstance(x, dict)]
                elif name in ('AskUserQuestion', 'ExitPlanMode'):
                    every = asked(given) or [('plan', [])]
                    turn.recorded, turn.sure, done = True, True, True
                    (turn.ask, turn.options), turn.parts = every[0], every if len(every) > 1 else []
                    talk.pending[part.get('id')] = True
                elif name == 'SendUserFile':
                    turn.files += [str(x) for x in given.get('files') or [] if str(x).lower().endswith(MEDIA)]
        if done:
            talk.finish(at)


def born(path: str) -> float:
    state = os.stat(path)
    return getattr(state, 'st_birthtime', state.st_mtime)


def describe(path: str) -> str:
    try:
        with open(path[:-6] + '.meta.json', encoding='utf-8') as file:
            return json.load(file).get('description', '')
    except (OSError, ValueError):
        return ''


def origin(row: dict):
    for name in ('turnOrigin', 'origin'):
        one = row.get(name)
        if one:
            return one.get('kind') if isinstance(one, dict) else one
    return None


class Codex(Tool):
    tool = 'Codex'

    def __init__(self, root: str) -> None:
        self.root, self.files, self.other = root, {}, set()
        self.home = os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex')

    def read(self, talks: dict) -> None:
        for path in glob.glob(os.path.join(glob.escape(self.home), 'sessions', '**', '*.jsonl'), recursive=True) + glob.glob(os.path.join(glob.escape(self.home), 'archived_sessions', '*.jsonl')):
            if path in self.files or path in self.other:
                continue
            with open(path, 'rb') as file:
                first = file.readline()
            if not first.endswith(b'\n'):
                continue
            try:
                meta = json.loads(first)['payload']
                inside(meta.get('cwd') or '', self.root)
            except (ValueError, KeyError, TypeError, AttributeError):
                self.bad += 1
                meta = {}
            if not inside(meta.get('cwd') or '', self.root):
                self.other.add(path)
                continue
            key = str(meta.get('id') or os.path.basename(path)[:-6])
            talk = Talk(key, self.tool, cwd=meta['cwd'], parent=parent_of(meta.get('source')), terminal=meta.get('source') == 'cli')
            self.files[path] = (Lines(path), talk)
        for path, (lines, talk) in self.files.items():
            if os.path.exists(path):
                for raw in lines:
                    self.safely(self.line, talk, raw)
            if talk.turns:
                talks[talk.key] = talk
        self.titles(talks)

    def line(self, talk: Talk, raw: bytes) -> None:
        if len(raw) > 4_000_000:
            return  # a picture inside the record
        try:
            row = json.loads(raw)
        except ValueError:
            return
        at, part = when(row.get('timestamp')), row.get('payload') or {}
        kind = part.get('type')
        if not at or row.get('type') == 'session_meta':
            return
        if row.get('type') == 'turn_context':
            talk.asks = part.get('approval_policy') != 'never'
        if kind == 'task_started':
            talk.begin(at, not talk.parent)
        elif kind == 'user_message':
            talk.hear(at, part.get('message', ''))
            talk.name(part.get('message', ''), 1 if not talk.title else 0)
        elif kind == 'task_complete' and talk.turns:
            turn = talk.turns[-1]
            turn.said = part.get('last_agent_message') or turn.said
            turn.files += mentioned(turn.said)
            talk.finish(at)
        elif kind == 'turn_aborted' and talk.turns:
            talk.turns[-1].recorded = True
            talk.finish(at)
        elif kind in ('function_call', 'custom_tool_call') and 'request_user_input' in str(part.get('name')) and talk.turns:
            try:
                every = asked(json.loads(part.get('arguments') or part.get('input') or '{}')) or [('', [])]
            except (ValueError, AttributeError):
                every = [('', [])]
            turn = talk.turns[-1]
            turn.recorded, turn.sure = True, True
            (turn.ask, turn.options), turn.parts = every[0], every if len(every) > 1 else []
            turn.end = at
            talk.pending[part.get('call_id')] = True
        elif kind in ('function_call_output', 'custom_tool_call_output') and talk.pending.pop(part.get('call_id'), None):
            talk.turns.append(Turn(at, True))
        if talk.turns:
            talk.beat(at)

    def titles(self, talks: dict) -> None:
        try:
            with open(os.path.join(self.home, 'session_index.jsonl'), encoding='utf-8') as file:
                for line in file:
                    row = json.loads(line)
                    if row.get('id') in talks:
                        talks[row['id']].name(row.get('thread_name', ''), 2)
        except (OSError, ValueError):
            pass


def parent_of(source) -> str:
    if isinstance(source, dict):
        for name, value in source.items():
            if name == 'parent_thread_id':
                return str(value)
            found = parent_of(value)
            if found:
                return found
    return ''


class Antigravity(Tool):
    tool = 'Antigravity'

    def __init__(self, root: str) -> None:
        self.root, self.files = root, {}
        self.home = os.path.expanduser('~/.gemini/antigravity')

    def read(self, talks: dict) -> None:
        for key, title, places, parent in self.known():
            path = os.path.join(self.home, 'brain', key, '.system_generated', 'logs', 'transcript.jsonl')
            if not os.path.exists(path):
                continue
            if path not in self.files:
                if not any(inside(one, self.root) for one in places):
                    continue
                self.files[path] = (Lines(path), Talk(key, self.tool, cwd=places[0], parent=parent))
            lines, talk = self.files[path]
            talk.name(title, 2)
            for raw in lines:
                self.safely(lambda: self.line(talk, json.loads(raw)))
            if talk.turns:
                talks[key] = talk

    def known(self) -> list:
        path = os.path.join(self.home, 'conversation_summaries.db')
        if not os.path.exists(path):
            return []
        try:
            db = sqlite3.connect(f'file:{urllib.parse.quote(path)}?mode=ro', uri=True, timeout=1)
            try:
                rows = db.execute('SELECT conversation_id, title, workspace_uris, parent_conversation_id FROM conversation_summaries').fetchall()
            finally:
                db.close()
        except sqlite3.Error:
            return []
        out = []
        for key, title, places, parent in rows:
            try:
                uris = [one for one in json.loads(places) if isinstance(one, str) and one.startswith('file://')]
            except (TypeError, ValueError):
                uris = re.findall(r'file://[^"\',\]\s]+', places or '')
            out.append((key, title or '', [from_uri(one) for one in uris if from_uri(one)], parent or ''))
        return out

    def line(self, talk: Talk, row: dict) -> None:
        at = when(row.get('created_at'))
        if not at:
            return
        if row.get('type') == 'USER_INPUT':
            talk.begin(at, True)
            talk.hear(at, row.get('content') if isinstance(row.get('content'), str) else '')
        elif row.get('type') == 'PLANNER_RESPONSE' and talk.turns:
            turn = talk.turns[-1]
            if row.get('content'):
                turn.said = row['content'].strip()
                turn.files += mentioned(turn.said)
            if row.get('tool_calls'):
                turn.end = 0.0
            elif row.get('status') == 'DONE':
                talk.finish(at)
        if talk.turns:
            talk.beat(at)


class Reader:
    """The records of one project, from every tool."""

    def __init__(self, root: str) -> None:
        self.root, self.talks, self.problems = root, {}, {}
        self.tools = [Claude(root), Codex(root), Antigravity(root)]

    def refresh(self) -> dict:
        for one in self.tools:
            try:
                one.read(self.talks)
                said = one.trouble()
                if said:
                    self.problems[one.tool] = said
                else:
                    self.problems.pop(one.tool, None)
            except Exception as error:  # one tool's changed format must not hide the others
                self.problems[one.tool] = f'{type(error).__name__}: {error}'
        return self.talks


# ---------- what was read, kept for the next start ----------
# Some projects have gigabytes of records. Only the program's own folder holds this, readable by the person alone.

def mark() -> str:
    """Differs when this program, Python or the places of the records differ: what was kept is then read anew."""
    out = hashlib.sha256(repr((sys.version_info[:2], [os.environ.get(one) for one in ('HOME', 'USERPROFILE', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME')])).encode())
    for name in ('records.py', 'asking.py'):
        with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), name), 'rb') as file:
            out.update(file.read())
    return out.hexdigest()


def ends(reader: Reader) -> dict:
    """The last bytes read of every file: they tell whether it only grew since. Raises OSError if one is gone."""
    out = {}
    for tool in reader.tools:
        for one in tool.files.values():
            lines = one[0] if isinstance(one, tuple) else one
            with open(lines.path, 'rb') as file:
                file.seek(max(0, lines.at - 64))
                out[lines.path] = file.read(min(lines.at, 64))
    return out


def forget(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def remember(reader: Reader, path: str) -> None:
    fresh = f'{path}.{os.getpid()}'
    try:
        held = {'mark': mark(), 'ends': ends(reader), 'reader': reader}
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as file:
            pickle.dump(held, file)
        os.replace(fresh, path)
    except OSError:  # a conversation was deleted: its words must not stay here
        forget(fresh)
        forget(path)


def recall(path: str, root: str):
    """The reader as it was kept, or None if anything it read was changed or deleted since."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'rb') as file:
            held = pickle.load(file)
        if held['mark'] == mark() and held['reader'].root == root and held['ends'] == ends(held['reader']):
            return held['reader']
    except Exception:  # whatever is wrong with it, the records themselves are still there
        pass
    forget(path)
    return None
