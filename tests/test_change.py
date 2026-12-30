"""One change, read from small made-up repositories. Nothing real is read, and nothing is written to them."""
import copy, http.client, json, os, subprocess, sys, tempfile, unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.realpath(__file__)), '../skills/project-status/scripts')
HOME = tempfile.TemporaryDirectory()
ENV = {**os.environ, 'HOME': HOME.name, 'USERPROFILE': HOME.name, 'GIT_CONFIG_GLOBAL': os.devnull, 'PROJECT_STATUS_HOME': os.path.join(HOME.name, '.ps'), 'PROJECT_STATUS_NO_BROWSER': '1', 'PROJECT_STATUS_PORT': '0',
       **{f'GIT_{who}_{what}': 'a@b.c' for who in ('AUTHOR', 'COMMITTER') for what in ('NAME', 'EMAIL')}}

PAGE = {'title': 'New door', 'why': 'It opens.', 'shows': [{'name': 'Door', 'before': 'shut', 'after': 'open', 'checked': 'run', 'how': 'opened it'}],
        'blocks': [{'id': 'all', 'name': 'Everything', 'files': ['*']}, {'id': 'hall', 'name': 'Hall', 'reached': True}, {'id': 'roof', 'name': 'Roof'}], 'links': [['hall', 'all']],
        'watch': [{'title': 'It squeaks', 'text': 'A little.', 'checked': 'none', 'code': [{'file': 'door.py', 'from': 2, 'to': 3}]}],
        'undo': {'text': 'Easy.', 'command': 'git revert x', 'checked': 'none'}}


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory(dir=HOME.name); r = cls.root = os.path.realpath(cls.dir.name) + '/house'; os.makedirs(r)
        cls.git('init', '-q', '-b', 'main'); cls.put('door.py', 'a = 1\nb = 2\nc = 3\n'); cls.put('hall.py', 'import door\n'); cls.put('old name.txt', 'one\ntwo\nthree\nfour\n'); cls.put('gone.txt', 'x\n'); cls.put('.gitignore', 'data/\n')
        cls.first = cls.keep('first')
        cls.put('door.py', 'a = 1\nb = 5\nc = 3\nd = 4\n'); os.rename(r + '/old name.txt', r + '/新 名字.txt'); os.remove(r + '/gone.txt'); cls.put('pic.png', b'\0\1\2'); cls.second = cls.keep('second')
        cls.git('checkout', '-q', '-b', 'side'); cls.put('side.py', 's = 1\n'); cls.keep('side one'); cls.put('side.py', 's = 2\n'); cls.side = cls.keep('side two')
        cls.git('checkout', '-q', 'main'); cls.put('late.py', 'l = 1\n'); cls.keep('late')

    @classmethod
    def git(cls, *args):
        return subprocess.run(['git', '-C', cls.root, *args], env=ENV, check=True, capture_output=True, text=True, encoding='utf-8').stdout.strip()

    @classmethod
    def put(cls, path, body):
        os.makedirs(os.path.dirname(f'{cls.root}/{path}'), exist_ok=True)
        with open(f'{cls.root}/{path}', 'wb') as f: f.write(body if isinstance(body, bytes) else body.encode())

    @classmethod
    def keep(cls, title):
        cls.git('add', '-A'); cls.git('commit', '-q', '-m', title); return cls.git('rev-parse', 'HEAD')

    def run_(self, *args):
        return subprocess.run([sys.executable, os.path.join(SCRIPTS, 'status.py'), *args], env=ENV, capture_output=True, text=True, encoding='utf-8', timeout=60)

    def facts(self, *ref):
        done = self.run_('change', self.root, *ref); self.assertEqual(done.returncode, 0, done.stderr); return json.loads(done.stdout)

    def refused(self, said, ref=None, **changes):
        done = self.run_('page', self.root, ref or self.second, json.dumps({**copy.deepcopy(PAGE), **changes})); self.assertNotEqual(done.returncode, 0); self.assertIn(said, done.stderr); self.assertNotIn('Traceback', done.stderr)


class Reading(Case):
    def test_a_commit_with_a_rename_a_removal_and_a_picture(self):
        f = self.facts(self.second); files = {one['path']: one for one in f['files']}
        self.assertEqual(set(files), {'door.py', '新 名字.txt', 'gone.txt', 'pic.png'}); self.assertEqual((files['door.py']['add'], files['door.py']['del']), (2, 1))
        self.assertEqual(files['新 名字.txt']['was'], 'old name.txt'); self.assertTrue(files['pic.png']['binary']); self.assertEqual(f['mentioned_in']['door.py'], ['hall.py']); self.assertEqual([c['title'] for c in f['commits']], ['second'])
        self.assertTrue(os.path.isdir(f['copies']['scratch'])); self.assertTrue(os.path.exists(f['copies']['before'] + '/gone.txt')); self.assertFalse(os.path.exists(f['copies']['after'] + '/gone.txt'))

    def test_the_first_commit_a_branch_and_a_range(self):
        self.assertEqual(self.facts(self.first)['total'], {'files': 5, 'add': 10, 'del': 0})
        f = self.facts('side'); self.assertEqual([one['path'] for one in f['files']], ['side.py'], 'what main did meanwhile is not part of the branch'); self.assertEqual(len(f['commits']), 2)
        self.assertEqual(self.facts(f'{self.first}..{self.second}')['change'], self.facts(self.second)['change'])

    def test_an_unknown_name_and_an_option_are_refused(self):
        for ref in ('nope', '--output=/tmp/x', '-p'):
            done = self.run_('change', self.root, ref); self.assertIn('git does not know', done.stderr); self.assertNotIn('Traceback', done.stderr)

    def test_a_folder_without_git_or_commits(self):
        with tempfile.TemporaryDirectory(dir=HOME.name) as d:
            self.assertIn('no git', self.run_('change', d).stderr); subprocess.run(['git', 'init', '-q', d], check=True); self.assertIn('no commit', self.run_('change', d).stderr)


class Settings(Case):
    def test_the_persons_git_settings_change_nothing(self):
        name = 'say hi.py' if os.name == 'nt' else 'say "hi".py'
        self.put('door.py', 'a = 9\n'); self.put(name, 'q = 1\n'); self.keep('quotes'); self.put(name, 'q = 2\n'); self.put('door.py', 'a = 8\n')
        for setting, value in (('diff.noprefix', 'true'), ('diff.mnemonicPrefix', 'true'), ('color.ui', 'always'), ('color.diff', 'always'), ('diff.external', 'false')): self.git('config', setting, value)
        done = self.run_('page', self.root, 'uncommitted', json.dumps({**PAGE, 'watch': []})); self.assertEqual(done.returncode, 0, done.stderr)
        key = done.stdout.strip().split('p=')[1]
        with open(os.path.join(HOME.name, '.ps', 'changes', key.split('&')[0], key.split('c=')[1] + '.json'), encoding='utf-8') as f: patches = {o['path']: o['patch'] for o in json.load(f)['files']}
        self.assertEqual(patches, {'door.py': '@@ -1 +1 @@\n-a = 9\n+a = 8\n', name: '@@ -1 +1 @@\n-q = 1\n+q = 2\n'}); self.run_('stop')

    def test_committed_keys_are_not_in_the_copies_and_git_is_left_alone(self):
        self.put('app/.env', 'KEY=1\n'); self.put('app/.env.example', 'KEY=\n'); self.put('secrets.py', 's = 1\n'); self.keep('keys'); self.put('hall.py', 'import door, os\n'); os.utime(self.root + '/door.py', (1, 1))
        index = os.stat(self.root + '/.git/index'); f = self.facts(); same = os.stat(self.root + '/.git/index'); self.assertEqual((index.st_mtime_ns, index.st_ino), (same.st_mtime_ns, same.st_ino))
        self.assertEqual([one['path'] for one in f['files']], ['hall.py']); self.assertEqual(f['copies']['not_copied'], ['app/.env'])
        for side in ('before', 'after'): self.assertEqual([os.path.exists(f"{f['copies'][side]}/{p}") for p in ('app/.env', 'app/.env.example', 'secrets.py')], [False, True, True])


class Uncommitted(Case):
    def test_work_that_is_not_committed(self):
        self.assertEqual([c['title'] for c in self.facts()['commits']], ['late'], 'nothing is open, so the last commit')
        self.put('door.py', 'a = 1\nb = 6\nc = 3\nd = 4\n'); os.remove(self.root + '/late.py'); self.put('new/屋.py', 'n = 1\n'); self.put('.env', 'KEY=secret-value\n'); self.put('data/big', 'mine\n')
        before = self.git('status', '--porcelain'); f = self.facts(); after = f['copies']['after']
        self.assertEqual({one['path'] for one in f['files']}, {'door.py', 'late.py', 'new/屋.py', '.env'})
        with open(after + '/door.py') as file: self.assertIn('b = 6', file.read())
        self.assertTrue(os.path.exists(after + '/new/屋.py')); self.assertFalse(os.path.exists(after + '/late.py')); self.assertFalse(os.path.exists(after + '/.env')); self.assertFalse(os.path.exists(after + '/data')); self.assertEqual(f['copies']['not_copied'], ['.env'])
        done = self.run_('page', self.root, 'uncommitted', json.dumps(PAGE)); self.assertEqual(done.returncode, 0, done.stderr); url = done.stdout.strip()
        port, path = url.split(':')[2].split('/', 1); get = lambda: self.page(port, path.replace('change?', 'api/change?'))
        page = get(); self.assertFalse(page['moved']); self.assertNotIn('secret-value', json.dumps(page)); self.assertEqual(next(o['patch'] for o in page['files'] if o['path'] == 'new/屋.py'), '+n = 1\n')
        self.refused('cannot be quoted', 'uncommitted', watch=[{**PAGE['watch'][0], 'code': [{'file': '.env', 'from': 1}]}])
        self.assertEqual(self.git('status', '--porcelain'), before); self.put('door.py', 'a = 2\n'); self.assertTrue(get()['moved']); self.run_('stop')

    def page(self, port, path):
        c = http.client.HTTPConnection('127.0.0.1', int(port), timeout=20); c.request('GET', '/' + path); body = c.getresponse().read(); c.close(); return json.loads(body)


class Writing(Case):
    def test_what_a_page_may_not_do(self):
        self.refused('are in no block: gone.txt', blocks=[{'id': 'a', 'name': 'A', 'files': ['door.py', 'pic.png', '新*']}])
        self.refused('none of the changed files match', blocks=[{'id': 'a', 'name': 'A', 'files': ['*']}, {'id': 'h', 'name': 'Hall', 'files': ['hall.py']}])
        self.refused('called checked', shows=[{**PAGE['shows'][0], 'how': ''}]); self.refused('needs "checked"', undo={'text': 'Easy.'}); self.refused('"shows" is empty', shows=[])
        self.refused('has 4 lines', watch=[{**PAGE['watch'][0], 'code': [{'file': 'door.py', 'from': 3, 'to': 9}]}]); self.refused('cannot be quoted', watch=[{**PAGE['watch'][0], 'code': [{'file': '../../x', 'from': 1}]}])
        self.refused('links join two', links=[['hall', 'cellar']]); self.refused('no row "x"', row='x'); self.refused('the most is 60', title='x' * 61)
        self.refused('is not a picture', shows=[{**PAGE['shows'][0], 'after_pics': ['door.py']}])

    def test_a_page_keeps_the_facts_from_git(self):
        done = self.run_('page', self.root, self.second, json.dumps({**PAGE, 'shows': [{**PAGE['shows'][0], 'after_pics': ['pic.png']}]})); self.assertEqual(done.returncode, 0, done.stderr)
        with open(os.path.join(HOME.name, '.ps', 'changes', done.stdout.split('p=')[1].split('&')[0], self.second[:9] + '.json'), encoding='utf-8') as f: page = json.load(f)
        self.assertEqual([b['state'] for b in page['blocks']], ['changed', 'reached', 'same']); self.assertEqual(page['watch'][0]['code'][0]['text'], 'b = 5\nc = 3'); self.assertIn('+b = 5', next(o['patch'] for o in page['files'] if o['path'] == 'door.py'))
        self.assertEqual({o['path']: (o['was'], o['binary']) for o in page['files']}, {'door.py': (None, False), '新 名字.txt': ('old name.txt', False), 'gone.txt': (None, False), 'pic.png': (None, True)})
        port, key = int(done.stdout.split(':')[2].split('/')[0]), done.stdout.strip().split('?')[1]
        for path, code in ((f'/change?{key}', 200), (f'/shot?{key}&n=0', 200), (f'/shot?{key}&n=1', 404), (f'/shot?{key}&n=../0', 404), (f'/api/change?{key}x/../..', 404)):
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=20); c.request('GET', path); self.assertEqual(c.getresponse().status, code, path); c.close()
        c = http.client.HTTPConnection('127.0.0.1', port, timeout=20); c.request('GET', '/api/state?' + key); self.assertEqual([one['title'] for one in json.loads(c.getresponse().read())['changes']], ['New door']); c.close()
        self.assertEqual(self.git('status', '--porcelain'), ''); self.run_('stop')


def tearDownModule():
    sys.path.insert(0, SCRIPTS)
    from change import drop
    drop(HOME.name)
    HOME.cleanup()


if __name__ == '__main__':
    unittest.main()
