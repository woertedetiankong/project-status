"""Run: python3 -m unittest discover -s tests   (made-up records in a temporary home; nothing real is read)"""
import http.client, json, os, pathlib, re, sqlite3, subprocess, sys, tempfile, time, unittest
from datetime import datetime, timezone

SCRIPTS = os.path.join(os.path.dirname(os.path.realpath(__file__)), '../skills/project-status/scripts')
sys.path.insert(0, SCRIPTS)
from asking import question  # noqa: E402

NOW = time.time()
iso = lambda back: datetime.fromtimestamp(NOW - back, timezone.utc).isoformat().replace('+00:00', 'Z')


class Asking(unittest.TestCase):
    def test_what_asks(self):
        for text in ('做好了。\n\n你同意的话，我就开始。', 'Done.\n\nShould I push it?', '看过没问题，说一声我就提交。', '改好了。\n\n要加的话我现在就做。', 'It is ready. Let me know which one you want.'):
            self.assertTrue(question(text)[1], text)

    def test_what_does_not(self):
        for text in ('三、还缺什么？\n\n什么都不缺。', '下一篇是“怎么养玫瑰？”。', '还在跑，继续等。', 'All tests pass.', '有什么我可以帮你的吗？', '', '```\nok?\n```'):
            self.assertFalse(question(text)[1], text)

    def test_what_is_settled_and_an_offer_to_stop_something_do_not_ask(self):
        for text in ('The test stays, and I noted your decision in CLAUDE.md so it is not raised again.', 'Your approval is recorded, and the rest is being made now.', 'The server is running; tell me when you want it stopped.',
                     'It keeps running until you tell me to stop it.', '服务在后台运行，要停的时候告诉我。', '开发服务器还开着，你看完说一声我来关。', '开发服务器还开着，不用了告诉我，我来关。'):
            self.assertFalse(question(text)[1], text)
        for text in ('Your verdict on the look is still open.', 'I will not push until you tell me.', 'I noted your decision. Tell me which one goes first.', '你看完说一声，我就提交。', '等你决定。'):
            self.assertTrue(question(text)[1], text)

    def test_a_list_of_sources_at_the_end_hides_nothing(self):
        self.assertTrue(question('要不要我先做原型？\n\nSources:\n- [a](https://a.b)')[1])


    def test_a_question_above_its_options_or_above_a_few_closing_words(self):
        for text, asks in (('都做好了。\n\n接下来你想先做哪一个？\n\n- 1. 修登录\n- 2. 优化首页', '接下来你想先做哪一个？'), ('Which one first?\n\n1. Login\n2. Speed', 'Which one first?'), ('- 要不要做英文配音版？\n\n步骤写在 README 里。', '要不要做英文配音版？'),
                           ('**Pictures:** keep them here, or move them?\n\nThis should go out soon.', 'Pictures: keep them here, or move them?')):
            self.assertEqual(question(text), (asks, True), text)
        for text in ('## 你需要做什么？\n\n打开它就行。', '**你需要做什么？**\n\n打开它就行。', '1. **以后每天怎么更新？**\n   - 全自动。', '会影响你的旧数据吗？\n\n不会，只影响新订单。', '玩完只问一句：“你觉得好玩吗？”\n\n多数人说好就行。',
                     '你想换哪张？\n\n' + '后来定了。\n\n' * 8):
            self.assertEqual(question(text), ('', False), text)


class Papers(unittest.TestCase):
    def test_the_files_a_message_names(self):
        from records import from_uri, papers
        self.assertEqual(papers('See [lines](docs/ep%201.md), [a](/x/b.ts:41-48), `web/cart.ts:3`, [a](/x/b.ts#L4), `npm test`, [site](https://a.b/c.md), [pic](out/a.png), `docs/ep 1.md`'),
                         ['docs/ep 1.md', '/x/b.ts', 'web/cart.ts'])
        self.assertEqual(from_uri('file:///d%3A/llm/eval'), os.path.normpath('d:/llm/eval'))
        self.assertEqual(from_uri('file:///Users/a/my%20shop'), os.path.normpath('/Users/a/my shop'))


class Above(unittest.TestCase):
    def test_a_conversation_opened_in_a_folder_above_counts_if_enough_of_it_was_here(self):
        from unittest import mock
        from board import again
        from records import Reader
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.realpath(folder); work, root = os.path.join(home, 'work'), os.path.join(home, 'work', 'shop'); os.makedirs(root)
            place = os.path.join(home, '.claude', 'projects', ''.join(c if c.isalnum() else '-' for c in work)); os.makedirs(os.path.join(place, 'much', 'subagents'))
            def write(name, *stretches):
                with open(os.path.join(place, name + '.jsonl'), 'w', encoding='utf-8') as f:
                    for n, (cwd, many) in enumerate(stretches):
                        for i in range(many): f.write(json.dumps({'cwd': cwd, 'entrypoint': 'cli', 'type': 'user', 'uuid': f'{name}{n}-{i}', 'timestamp': iso(900 - n * 50 - i), 'message': {'content': f'{name} {i}'}}, separators=(',', ':')) + '\n')
            write('much', (work, 6), (root, 6)); write('little', (work, 60), (root, 6)); write('none', (work, 9)); write('likeness', (work, 2), (root + '-2', 9))
            write('much/subagents/agent-a', (work, 3), (root, 1))
            with mock.patch.dict(os.environ, {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CONFIG_DIR': os.path.join(home, '.claude'), 'CODEX_HOME': os.path.join(home, '.codex')}):
                reader = Reader(root); talks = reader.refresh()
                self.assertEqual((set(talks), reader.problems), ({'much', 'agent-a'}, {}))
                self.assertEqual(again(talks['much'], root), f"cd '{work}'; claude --resume much" if os.name == 'nt' else f'cd {work} && claude --resume much')
                write('little', (work, 60), (root, 60)); self.assertIn('little', reader.refresh(), 'it went on in the project')


class Halted(unittest.TestCase):
    def test_what_stopped_in_the_middle_and_what_only_takes_long(self):
        from unittest import mock
        import board
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.realpath(folder); root = os.path.join(home, 'shop'); os.makedirs(root)
            place = os.path.join(home, '.claude', 'projects', ''.join(c if c.isalnum() else '-' for c in root))
            def write(name, back, mode='default', tool='Bash', started=False, stop='tool_use'):
                rows = [{'type': 'user', 'uuid': name + '1', 'cwd': root, 'entrypoint': 'cli', 'timestamp': iso(back + 60), 'message': {'content': name}, **({'permissionMode': mode} if mode else {})}]
                if started: rows.append({'type': 'call-started', 'toolUseId': name, 'timestamp': iso(back)})  # it can come before the call itself
                rows.append({'type': 'assistant', 'uuid': name + '2', 'cwd': root, 'timestamp': iso(back), 'message': {'stop_reason': stop, 'content': [{'type': 'tool_use', 'id': name, 'name': tool, 'input': {'description': 'Delete ' + name}}]}})
                path = os.path.join(place, *name.split('/')) + '.jsonl'; os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f: f.writelines(json.dumps(r, separators=(',', ':')) + '\n' for r in rows)
            write('waits', 240); write('just-now', 100); write('runs', 240, started=True); write('free', 240, 'bypassPermissions'); write('closed', 1200, 'bypassPermissions')
            write('long-gone', 4 * 86400); write('ended', 1200, stop='end_turn'); write('sends', 1200, tool='Agent'); write('sends/subagents/agent-a', 240, None)
            with mock.patch.dict(os.environ, {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CONFIG_DIR': os.path.join(home, '.claude'), 'CODEX_HOME': os.path.join(home, '.codex')}), mock.patch.object(board, 'HOME', os.path.join(home, 'ps')):
                one = board.Board(root); s = one.state(); halted = {w['title']: w for w in s['waits'] if w.get('halt')}
                self.assertEqual({name: (w['asks'], w['wants']) for name, w in halted.items()}, {'waits': (True, 'Delete waits'), 'closed': (False, '')})
                self.assertEqual({r['n'] for r in s['runs'] if r['live']}, {'just-now', 'runs', 'free', 'sends/subagents/agent-a'})
                self.assertEqual({(h['talk'], h['may_need_permission']) for h in one.brief()['halted']}, {('waits', True), ('closed', False)}); self.assertEqual(one.brief()['waiting'], [])
                key = halted['waits']['key']; still = lambda: key in {w['key'] for w in one.state()['waits']}
                board.merge(one.id, {'done': [key]}); self.assertFalse(still()); board.merge(one.id, {'undone': [key]}); self.assertTrue(still())


class Kept(unittest.TestCase):
    def test_what_was_read_is_kept_and_dropped_when_a_record_changed_or_went(self):
        from unittest import mock
        import board
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.realpath(folder); root = os.path.join(home, 'shop'); os.makedirs(root); place = os.path.join(home, '.claude', 'projects', ''.join(c if c.isalnum() else '-' for c in root)); os.makedirs(place)
            row = lambda n, back: json.dumps({'cwd': root, 'type': 'user', 'uuid': str(n), 'timestamp': iso(back), 'message': {'content': f'word {n}'}}, separators=(',', ':')) + '\n'
            for name in 'ab':
                with open(os.path.join(place, name + '.jsonl'), 'w', encoding='utf-8') as f: f.write(row(name, 900))
            with mock.patch.dict(os.environ, {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CONFIG_DIR': os.path.join(home, '.claude'), 'CODEX_HOME': os.path.join(home, '.codex')}), mock.patch.object(board, 'HOME', os.path.join(home, 'ps')), mock.patch.object(board, 'SLOW', -1):
                heard = lambda one: sorted(text for talk in one.reader.talks.values() for _, text in talk.heard)
                one = board.Board(root); one.state(); path = board.kept_path(one.id)
                if os.name == 'posix':
                    self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
                with open(os.path.join(place, 'a.jsonl'), 'a', encoding='utf-8') as f: f.write(row('c', 800))
                two = board.Board(root); self.assertTrue(two.slow); self.assertEqual(heard(two), ['word a', 'word b'], 'known before anything is read'); two.state(); self.assertEqual(heard(two), ['word a', 'word b', 'word c'])
                with open(os.path.join(place, 'a.jsonl'), 'w', encoding='utf-8') as f: f.write(row('x', 900) + row('y', 800))
                three = board.Board(root); self.assertFalse(three.slow); self.assertFalse(os.path.exists(path)); three.state(); self.assertEqual(heard(three), ['word b', 'word x', 'word y'])
                os.remove(os.path.join(place, 'b.jsonl')); self.assertTrue(os.path.exists(path)); three.keep(); self.assertFalse(os.path.exists(path), 'the words of a deleted conversation do not stay')
                with open(path, 'wb') as f: f.write(b'broken')
                four = board.Board(root); four.state(); self.assertEqual(heard(four), ['word x', 'word y'])


class Together(unittest.TestCase):
    def test_what_belongs_to_a_project_inside_another_counts_once(self):
        from unittest import mock
        import board
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.realpath(folder); outer, inner = os.path.join(home, 'work'), os.path.join(home, 'work', 'shop'); os.makedirs(inner)
            for root, name, back in ((outer, 'a', 500), (outer, 'b', 5 * 86400), (inner, 'c', 400)):
                place = os.path.join(home, '.claude', 'projects', ''.join(c if c.isalnum() else '-' for c in root)); os.makedirs(place, exist_ok=True)
                with open(os.path.join(place, name + '.jsonl'), 'w', encoding='utf-8') as f:
                    for n, (kind, message) in enumerate((('user', {'content': name}), ('assistant', {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': f'Done.\n\nShould I ship {name}?'}]}))):
                        f.write(json.dumps({'cwd': root, 'type': kind, 'uuid': name + str(n), 'timestamp': iso(back - n), 'message': message}, separators=(',', ':')) + '\n')
            with mock.patch.dict(os.environ, {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CONFIG_DIR': os.path.join(home, '.claude'), 'CODEX_HOME': os.path.join(home, '.codex')}), mock.patch.object(board, 'HOME', os.path.join(home, 'ps')):
                small, big = board.Board(inner), board.Board(outer); one = small.summary([]); all_ = big.summary([small])
                self.assertEqual([w['q'] for w in one['waits']], ['Should I ship c?'])
                self.assertEqual(([w['q'] for w in all_['waits']], all_['older'], all_['apart']), (['Should I ship a?'], 1, ['shop']))
                self.assertEqual(len(big.summary([])['waits']), 2, 'alone it has both')


class Several(unittest.TestCase):
    def test_every_question_of_one_message_is_kept(self):
        from unittest import mock
        import board
        ask = {'questions': [{'question': 'Which price?', 'options': [{'label': '5'}, {'label': '7'}]}, {'question': 'Which day?', 'options': []}]}; parts = [['Which price?', ['5', '7']], ['Which day?', []]]
        with tempfile.TemporaryDirectory() as folder:
            home = os.path.realpath(folder); root = os.path.join(home, 'shop'); os.makedirs(root); place = os.path.join(home, '.claude', 'projects', ''.join(c if c.isalnum() else '-' for c in root)); os.makedirs(place); os.makedirs(os.path.join(home, '.codex', 'sessions'))
            def write(path, rows):
                with open(path, 'w', encoding='utf-8') as f: f.writelines(json.dumps(r, separators=(',', ':')) + '\n' for r in rows)
            write(os.path.join(place, 'c.jsonl'), [{'cwd': root, 'type': 'user', 'uuid': '1', 'timestamp': iso(900), 'message': {'content': 'go'}},
                                       {'cwd': root, 'type': 'assistant', 'uuid': '2', 'timestamp': iso(800), 'message': {'stop_reason': 'tool_use', 'content': [{'type': 'tool_use', 'id': 'q', 'name': 'AskUserQuestion', 'input': ask}]}}])
            write(os.path.join(home, '.codex', 'sessions', 'x.jsonl'), [{'timestamp': iso(900), 'type': 'session_meta', 'payload': {'id': 'x', 'cwd': root}}, {'timestamp': iso(890), 'type': 'event_msg', 'payload': {'type': 'task_started'}},
                                                      {'timestamp': iso(700), 'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'request_user_input', 'call_id': 'q', 'arguments': json.dumps(ask)}}])
            with mock.patch.dict(os.environ, {'HOME': home, 'USERPROFILE': home, 'CLAUDE_CONFIG_DIR': os.path.join(home, '.claude'), 'CODEX_HOME': os.path.join(home, '.codex')}), mock.patch.object(board, 'HOME', os.path.join(home, 'ps')):
                one = board.Board(root); waits = json.loads(json.dumps(one.state()['waits'])); self.assertEqual({w['tool']: (w['q'], w['options'], w['parts']) for w in waits}, {tool: ('Which price?', ['5', '7'], parts) for tool in ('Claude Code', 'Codex')})
                self.assertEqual([len(w['all_questions']) for w in one.brief()['waiting']], [2, 2]); self.assertEqual([w['parts'] for w in one.summary([])['waits']], [2, 2])


class Saving(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        import board
        from change import drop
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup); self.addCleanup(drop, folder.name); self.home = os.path.realpath(folder.name); self.root = os.path.join(self.home, 'shop'); os.makedirs(self.root); self.board = board
        for one in (mock.patch.dict(os.environ, {'HOME': self.home, 'USERPROFILE': self.home, 'CLAUDE_CONFIG_DIR': os.path.join(self.home, '.claude'), 'CODEX_HOME': os.path.join(self.home, '.codex'), 'GIT_CONFIG_GLOBAL': os.devnull}), mock.patch.object(board, 'HOME', os.path.join(self.home, 'ps'))): one.start(); self.addCleanup(one.stop)
        for name in ('a.py', 'one.png', 'two.png'):
            with open(os.path.join(self.root, name), 'w', encoding='utf-8') as f: f.write(name * 9)
        self.git('init', '-q'); self.git('add', '-A'); self.git('commit', '-qm', 'one'); self.id = board.id_of(self.root)

    def git(self, *args):
        subprocess.run(['git', '-C', self.root, '-c', 'user.name=a', '-c', 'user.email=a@b.c', *args], check=True, capture_output=True)

    def about(self, picture, rows=()):
        return {'about': {'now': 'ok', 'features': [{'id': 'f', 'name': 'F', 'what': 'w', 'state': 'partly', 'missing': 'm', 'files': ['a.py'], 'pics': [picture], 'rows': list(rows)}]}}

    def test_a_refused_overview_leaves_the_pictures_in_use(self):
        here = lambda: sorted(os.listdir(f'{self.home}/ps/about/{self.id}')); kept = lambda: [name for one in self.board.notes_of(self.id)['about']['features'] for name in one['kept']]
        self.board.merge(self.id, self.about('one.png'), self.root); old = kept(); self.assertEqual(here(), old); time.sleep(1.1)  # the time is in the name
        with self.assertRaises(ValueError): self.board.merge(self.id, self.about('two.png', ['nowhere']), self.root)
        self.assertEqual(kept(), old); self.assertLessEqual(set(old), set(here()))
        self.board.merge(self.id, self.about('two.png'), self.root); self.assertEqual(here(), kept(), 'what nothing shows any more is gone')

    def test_what_the_page_saves_while_an_overview_is_made_stays(self):
        from unittest import mock
        def refresh(reader): self.board.merge(self.id, {'done': ['a@1']}); return {}
        with mock.patch.object(self.board.Reader, 'refresh', refresh): self.board.merge(self.id, self.about('one.png'), self.root)
        notes = self.board.notes_of(self.id); self.assertEqual((notes['done'], notes['about']['now']), (['a@1'], 'ok'))

    def test_two_programs_that_save_wait_for_each_other(self):
        code = f"import sys; sys.path.insert(0, {SCRIPTS!r}); import board; board.merge({self.id!r}, {{'done': ['b@2']}})"
        with self.board.alone(self.id):
            other = subprocess.Popen([sys.executable, '-c', code], env={**os.environ, 'PROJECT_STATUS_HOME': os.path.join(self.home, 'ps')})
            with self.assertRaises(subprocess.TimeoutExpired): other.wait(1)
        self.assertEqual(other.wait(20), 0); self.assertEqual(self.board.notes_of(self.id)['done'], ['b@2'])

    def test_a_renamed_file_is_one_file_that_is_not_committed(self):
        from overview import not_committed
        self.git('mv', 'a.py', 'b.py')
        with open(self.root + '/new.txt', 'w') as f: f.write('n')
        self.assertEqual(sorted(not_committed(self.root)), ['b.py', 'new.txt'])


class Whole(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory(); home = cls.home = os.path.realpath(cls.dir.name)
        cls.root = os.path.join(home, 'work', 'shop'); os.makedirs(os.path.join(cls.root, 'out')); os.makedirs(os.path.join(home, 'work', 'shop-2'))
        with open(os.path.join(cls.root, 'out', 'a.png'), 'wb') as f: f.write(b'0123456789')
        with open(os.path.join(home, 'secret.png'), 'wb') as f: f.write(b'no')
        try:
            os.symlink(os.path.join(home, 'secret.png'), os.path.join(cls.root, 'out', 'link.png'))
        except OSError:
            pass  # Windows without developer mode cannot make symlinks
        for path in (os.path.join(cls.root, 'plan.md'), os.path.join(home, 'secret.txt')):
            with open(path, 'w', encoding='utf-8') as f: f.write('x')
        cls.env = {**os.environ, 'HOME': home, 'USERPROFILE': home, 'CLAUDE_CONFIG_DIR': os.path.join(home, '.claude'), 'CODEX_HOME': os.path.join(home, '.codex'), 'GIT_CONFIG_GLOBAL': os.devnull, 'PROJECT_STATUS_HOME': os.path.join(home, '.ps'), 'PROJECT_STATUS_NO_BROWSER': '1', 'PROJECT_STATUS_PORT': '0', 'PROJECT_STATUS_CHECK': '1'}
        slug = re.sub(r'[^A-Za-z0-9]', '-', cls.root); base = {'cwd': cls.root, 'entrypoint': 'cli'}
        user = lambda u, t, back, **k: {**base, 'type': 'user', 'uuid': u, 'timestamp': iso(back), 'turnOrigin': {'kind': 'human'}, 'message': {'content': t}, **k}
        said = lambda u, t, back, stop='end_turn', **k: {**base, 'type': 'assistant', 'uuid': u, 'timestamp': iso(back), 'message': {'stop_reason': stop, 'content': [{'type': 'text', 'text': t}]}, **k}
        cls.write(f'/.claude/projects/{slug}/c1.jsonl', [user('1', 'build it', 9000), said('2', 'Drawn: [a](out/a.png) [s](out/link.png) [x](../../secret.png)\n\nShould I go on?', 8000), user('3', 'yes', 7000), said('4', 'Working', 200, 'tool_use'),
                  {'type': 'ai-title', 'aiTitle': 'Shop front', 'sessionId': 'c1'}])
        cls.write(f'/.claude/projects/{slug}/c1/subagents/agent-s1.jsonl', [user('s1', 'go', 6000), said('s2', 'Shall I?', 5000)])
        cls.write(f'/.claude/projects/{slug}/c1/subagents/agent-s1.meta.json', None, {'description': 'Draw the door'})
        cls.write(f'/.claude/projects/{slug}/c2.jsonl', [user('1', 'build it', 9000), user('5', 'price?', 4000), said('6', 'Two prices fit.', 3900, 'tool_use'),
                  {**base, 'type': 'assistant', 'uuid': '7', 'timestamp': iso(3890), 'message': {'stop_reason': 'tool_use', 'content': [{'type': 'tool_use', 'id': 'q', 'name': 'AskUserQuestion', 'input': {'questions': [{'question': 'Which price?', 'options': [{'label': '5'}, {'label': '7'}]}]}}]}},
                  {**base, 'type': 'system', 'subtype': 'away_summary', 'uuid': '8', 'timestamp': iso(3000), 'content': 'You are choosing a price. (turn off recaps in /config)'}])
        cls.write(f'/.claude/projects/{slug}-2/o.jsonl', [{**user('9', 'other', 100), 'cwd': cls.root + '-2'}])
        cx = lambda back, kind, **k: {'timestamp': iso(back), 'type': 'event_msg', 'payload': {'type': kind, **k}}
        cls.write('/.codex/sessions/2026/r1.jsonl', [{'timestamp': iso(9500), 'type': 'session_meta', 'payload': {'id': 'x1', 'cwd': cls.root, 'source': 'cli'}}, cx(9400, 'task_started'), cx(9300, 'task_complete', last_agent_message='[计划](plan.md) `gone.md` [x](../../secret.txt)\n\n你先看看，哪张好？')])
        cls.write('/.codex/sessions/2026/r2.jsonl', [{'timestamp': iso(9500), 'type': 'session_meta', 'payload': {'id': 'x2', 'cwd': '/elsewhere'}}, cx(9400, 'task_started')])
        cls.write('/.codex/session_index.jsonl', [{'id': 'x1', 'thread_name': '拍照'}])
        os.makedirs(os.path.join(home, '.gemini', 'antigravity')); db = sqlite3.connect(os.path.join(home, '.gemini', 'antigravity', 'conversation_summaries.db'))
        db.execute('CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, workspace_uris TEXT, parent_conversation_id TEXT)')
        db.execute('INSERT INTO conversation_summaries VALUES (?,?,?,?)', ('g1', 'Story', json.dumps([pathlib.Path(cls.root).as_uri()]), '')); db.commit(); db.close()
        cls.write('/.gemini/antigravity/brain/g1/.system_generated/logs/transcript.jsonl', [{'type': 'USER_INPUT', 'status': 'DONE', 'created_at': iso(2000)}, {'type': 'PLANNER_RESPONSE', 'status': 'DONE', 'content': 'All good.', 'created_at': iso(1900)}])
        cls.url = cls.run_('open', cls.root).stdout.strip(); cls.port, cls.p = int(cls.url.split(':')[2].split('/')[0]), cls.url.split('p=')[1]

    @classmethod
    def tearDownClass(cls):
        from change import drop
        cls.run_('stop'); drop(cls.home); cls.dir.cleanup()

    @classmethod
    def write(cls, path, rows, one=None):
        full = os.path.join(cls.home, *path.lstrip('/').split('/'))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f: f.write(json.dumps(one, ensure_ascii=False) if rows is None else ''.join(json.dumps(r, separators=(',', ':'), ensure_ascii=False) + '\n' for r in rows))

    @classmethod
    def run_(cls, *args, **k):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, 'status.py'), *args], env=cls.env, capture_output=True, text=True, encoding='utf-8', timeout=30, **k)

    def get(self, path, method='GET', body=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10); c.request(method, path, body, {k.replace('_', '-'): v for k, v in headers.items()}); r = c.getresponse(); out = r.status, r.read(), r.headers; c.close(); return out

    def state(self):
        return json.loads(self.get('/api/state?p=' + self.p)[1])

    def test_all_three_tools_are_on_one_page_and_other_projects_are_not(self):
        s = self.state(); self.assertEqual(s['problems'], {})
        self.assertEqual({(r['tool'], r['n']) for r in s['runs']}, {('Claude Code', 'Shop front'), ('Claude Code', 'Draw the door'), ('Claude Code', 'price?'), ('Codex', '拍照'), ('Antigravity', 'Story')})
        self.assertEqual([r['n'] for r in s['runs'] if r['live']], ['Shop front'])

    def test_what_waits(self):
        s = self.state(); waits = {w['q']: w for w in s['waits']}
        self.assertEqual({q for q, w in waits.items() if not w['b']}, {'Which price?', '你先看看，哪张好？'})
        self.assertIsNotNone(waits['Should I go on?']['b'], 'it was answered')
        self.assertEqual(waits['你先看看，哪张好？']['papers'], [os.path.join(self.root, 'plan.md')], 'only files that are there, in the project')
        self.assertNotIn('Shall I?', waits, 'a sub-agent asks the agent that sent it')
        self.assertEqual((waits['Which price?']['sure'], waits['Which price?']['options'], waits['Which price?']['recap'], waits['Which price?']['again']), (True, ['5', '7'], 'You are choosing a price.', 'claude --resume c2'))

    def test_the_brief_has_what_an_ai_needs(self):
        b = json.loads(self.run_('brief', self.root).stdout)
        self.assertIn('x1', {one['ask'].split('@')[0] for one in b['waiting']} ); self.assertEqual([one['title'] for one in b['stopped_without_asking']], ['Story'])
        self.assertIn(('agent-s1', 'c1'), {(one['talk'], one['under']) for one in b['not_named_yet']})

    def test_all_projects_on_one_page(self):
        self.assertIn(b'/api/projects', self.get('/')[1]); self.assertIn(b'/api/state', self.get('/?p=' + self.p)[1])
        known = json.loads(self.get('/api/projects')[1]); self.assertEqual([(one['id'], one['name'], one['where']) for one in known], [(self.p, 'shop', '')])
        self.assertEqual(self.get('/api/projects', Host='evil.example')[0], 403); self.assertFalse(self.state()['many'])
        url, rest = self.run_('all').stdout.split('\n', 1); shop, = json.loads(rest); self.assertTrue(url.endswith('/')); self.assertEqual(shop['project'], self.root)
        self.assertEqual({w['q'] for w in shop['waits']}, {'Which price?', '你先看看，哪张好？'}); self.assertEqual((shop['live'], shop['older'], shop['problems']), (1, 0, []))

    def test_only_pictures_inside_the_project_are_served(self):
        pics = self.state()['pics']; self.assertEqual([p['c'] for p in pics], ['a.png'])
        code, body, _ = self.get(f"/file?p={self.p}&i={pics[0]['id']}", Range='bytes=2-4'); self.assertEqual((code, body), (206, b'234'))
        self.assertEqual(self.get(f'/file?p={self.p}&i=../../secret.png')[0], 404)

    def test_other_sites_are_kept_out(self):
        self.assertEqual(self.get('/api/state?p=' + self.p, Host='evil.example')[0], 403)
        self.assertEqual(self.get('/api/done?p=' + self.p, 'POST', '{"key":"a"}')[0], 403)
        self.assertNotIn('Access-Control-Allow-Origin', self.get('/api/state?p=' + self.p)[2])

    def test_z_notes_group_rename_settle_and_refuse_a_wrong_row(self):
        wait = next(w for w in self.state()['waits'] if w['q'].startswith('你先看看'))
        note = {'rows': [{'id': 'photos', 'name': '照片'}], 'talks': {'x1': 'photos', 'c1': 'photos'}, 'names': {'agent-s1': '画门'}, 'asks': {wait['key']: {'q': '选照片'}},
                'extra': [{'key': 'lost', 'q': '看样图', 'since': iso(500), 'row': 'photos', 'files': ['out/a.png', '../../secret.png']}]}
        self.assertIn('Saved', self.run_('note', self.root, input=json.dumps(note)).stdout)
        s = self.state(); self.assertEqual({r['n'] for r in s['runs'] if r['l'] == 'photos'}, {'Shop front', '画门', '拍照'})
        lost = next(w for w in s['waits'] if w['key'] == 'lost'); self.assertEqual([f['c'] for f in lost['files']], ['a.png']); self.assertIn('选照片', [w['q'] for w in s['waits']])
        self.assertEqual(self.get('/api/done?p=' + self.p, 'POST', '{"key":"lost"}', X_Project_Status='1')[0], 200)
        self.assertNotIn('lost', [w['key'] for w in self.state()['waits']])
        self.assertEqual(self.get('/api/done?p=' + self.p, 'POST', '{"key":"lost","undo":true}', X_Project_Status='1')[0], 200); self.assertIn('lost', [w['key'] for w in self.state()['waits']], 'taken back')
        self.assertIn('Not saved', self.run_('note', self.root, input='{"talks":{"x1":"nowhere"}}').stderr)
        self.assertEqual(sorted(os.listdir(self.root)), ['out', 'plan.md'], 'nothing is written to the project')

    def test_the_overview_is_checked_and_keeps_track(self):
        from change import drop
        git = lambda *a: subprocess.run(['git', '-C', self.root, '-c', 'user.name=a', '-c', 'user.email=a@b.c', *a], env=self.env, check=True, capture_output=True, text=True, encoding='utf-8').stdout
        try:
            git('init', '-q'); git('add', '-A'); git('commit', '-q', '-m', 'one')
            f = {'id': 'shop', 'name': 'Shop', 'what': 'Sells.', 'state': 'works', 'how': 'bought one', 'files': ['out/*'], 'pics': ['out/a.png'], 'said': 'build it'}
            about = lambda **k: json.dumps({'about': {'now': 'It sells.', 'features': [f], **k}}); save = lambda text: self.run_('note', self.root, input=text)
            for text, said in ((about(features=[{**f, 'said': 'I never said this'}]), 'own words'), (about(features=[{**f, 'how': ''}]), 'is said to be works'), (about(features=[{**f, 'state': 'partly'}]), 'missing'), (about(features=[{**f, 'files': ['nope/*']}]), 'match none'),
                               (about(features=[{**f, 'rows': ['nowhere']}]), 'do not exist'), (about(asked=[{'id': 'a', 'text': 'x', 'state': 'todo'}]), '"note"'), (about(now=''), 'needs "now"'), (about(features=[{**f, 'pics': ['out']}]), 'not a picture')):
                done = save(text); self.assertIn(said, done.stderr); self.assertNotIn('Traceback', done.stderr)
            self.assertIsNone(self.state()['about'])
            done = save(about(asked=[{'id': 'price', 'said': 'price?', 'state': 'done'}], dropped=[{'id': 'old', 'text': 'Old'}])); self.assertIn('1 features', done.stdout, done.stderr)
            a = self.state()['about']; self.assertEqual((a['since']['later'], a['since']['features']['shop']['later'], a['since']['features']['shop']['last']), (0, False, 0)); pic = a['features'][0]['kept'][0]
            self.assertEqual(self.get(f'/still?p={self.p}&f={pic}')[1], b'0123456789'); self.assertEqual(self.get(f'/still?p={self.p}&f=../../notes/{self.p}.json')[0], 404)
            with open(os.path.join(self.root, 'out', 'b.txt'), 'w', encoding='utf-8') as file: file.write('b')
            git('add', '-A'); git('commit', '-q', '-m', 'two'); self.assertIn('Saved', save('{"about": {"gone": ["old"]}}').stdout); a = self.state()['about']; self.assertEqual((a['dropped'], a['features'][0]['kept'], a['now']), ([], [pic], 'It sells.'))
            with open(os.path.join(self.root, 'out', 'b.txt'), 'w', encoding='utf-8') as file: file.write('c')
            git('commit', '-q', '-am', 'three'); facts = json.loads(self.run_('project', self.root).stdout); self.assertEqual([line.split()[-1] for line in facts['commits']], ['three'])
            time.sleep(1.2); a = self.state()['about']; self.assertEqual((a['since']['later'], a['since']['features']['shop']['later'], a['since']['features']['shop']['last'] > 0), (1, True, True)); self.assertEqual(json.loads(self.run_('brief', self.root).stdout)['overview']['features_touched_since'], ['shop'])
        finally:
            drop(os.path.join(self.root, '.git'))
            if os.path.exists(os.path.join(self.root, 'out', 'b.txt')): os.remove(os.path.join(self.root, 'out', 'b.txt'))
            os.remove(os.path.join(self.home, '.ps', 'notes', f'{self.p}.json'))

    def test_it_starts_where_names_are_looked_up_slowly_or_a_proxy_is_set(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'sitecustomize.py'), 'w', encoding='utf-8') as f: f.write('import socket, time\nsocket.getfqdn = lambda *a: time.sleep(30)\n')
            for extra in ({'PYTHONPATH': d}, {'http_proxy': 'http://127.0.0.1:9', 'no_proxy': ''}):
                env = {**self.env, 'PROJECT_STATUS_HOME': os.path.join(d, str(len(extra))), **extra}
                go = lambda what: subprocess.run([sys.executable, os.path.join(SCRIPTS, 'status.py'), what, self.root], env=env, capture_output=True, text=True, encoding='utf-8', timeout=40)
                try:
                    done = go('open'); self.assertIn('http://127.0.0.1:', done.stdout, done.stderr)
                finally:
                    go('stop')

    def test_an_update_replaces_the_program_that_still_runs(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(SCRIPTS, os.path.join(d, 'new')); env = {**self.env, 'PROJECT_STATUS_HOME': os.path.join(d, 'ps')}
            go = lambda where, *a: subprocess.run([sys.executable, os.path.join(where, 'status.py'), *a], env=env, capture_output=True, text=True, encoding='utf-8', timeout=30).stdout
            def server():
                with open(os.path.join(d, 'ps', 'server.json'), encoding='utf-8') as f: return json.load(f)
            go(SCRIPTS, 'open', self.root); one = server(); go(SCRIPTS, 'open', self.root); self.assertEqual(server(), one)
            with open(os.path.join(d, 'new', 'board.py'), 'a', encoding='utf-8') as f: f.write('# newer\n')
            go(os.path.join(d, 'new'), 'open', self.root); two = server(); self.assertNotEqual(one['pid'], two['pid'])
            with self.assertRaises(OSError): http.client.HTTPConnection('127.0.0.1', one['port'], timeout=2).connect() if one['port'] != two['port'] else os.kill(one['pid'], 0)
            self.assertIn('Stopped', go(os.path.join(d, 'new'), 'stop'))

    def test_a_broken_file_hides_nothing_else(self):
        self.write('/.codex/sessions/2026/broken.jsonl', [[1]]); self.write('/.codex/sessions/2026/r0.jsonl', [{'type': 'session_meta', 'payload': []}])
        time.sleep(2.2); s = self.state(); self.assertEqual(s['problems'], {}); self.assertTrue({'Story', '拍照'} <= {r['n'] for r in s['runs']})

    def test_a_tool_that_changed_its_format_is_named_and_the_others_stay(self):
        from unittest import mock
        from records import Reader
        with mock.patch.dict(os.environ, {k: self.env[k] for k in ('HOME', 'USERPROFILE', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME')}):
            r = Reader(self.root); r.tools[0].read = lambda talks: 1 / 0
            self.assertEqual({t.tool for t in r.refresh().values()}, {'Codex', 'Antigravity'}); self.assertEqual(list(r.problems), ['Claude Code'])


if __name__ == '__main__':
    unittest.main()
