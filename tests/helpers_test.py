"""Helper contracts: discovery must not expose resolved secrets or include excluded projects."""
import contextlib, io, json, os, pathlib, runpy, subprocess, sys, tempfile, unittest
from unittest.mock import patch
ROOT = pathlib.Path(__file__).resolve().parents[1]

class ProbeTests(unittest.TestCase):
    def probes(self, *urls):
        script = str(ROOT / 'contents/scripts/probe.py')
        output = io.StringIO()
        with patch.object(sys, 'argv', [script, *urls]), contextlib.redirect_stdout(output):
            runpy.run_path(script, run_name='__main__')
        return output.getvalue().splitlines()

    def test_stalled_dns_cannot_hold_workers_or_process_open(self):
        script = str(ROOT / 'contents/scripts/probe.py')
        code = '''
import runpy, socket, sys, threading
socket.getaddrinfo = lambda *args, **kwargs: threading.Event().wait()
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        urls = [f'http://slow{i}.invalid/' for i in range(4)]
        result = subprocess.run([sys.executable, '-I', '-c', code, script, *urls],
                                capture_output=True, text=True, check=True, timeout=7)
        self.assertEqual(result.stdout.splitlines(), [url + ' 000 0' for url in urls])

    def test_dns_consumes_the_http_budget(self):
        now = [100.0]

        def lookup(*args, **kwargs):
            now[0] += 3
            return [(2, 1, 6, '', ('127.0.0.1', 80))]

        with patch('time.monotonic', side_effect=lambda: now[0]), patch('socket.getaddrinfo', lookup), \
                patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '204 0.1')) as curl:
            self.assertEqual(self.probes('http://localhost/'), ['http://localhost/ 204 0.1'])
            command = curl.call_args.args[0]
            self.assertEqual(float(command[command.index('-m') + 1]), 2)
            self.assertEqual(curl.call_args.kwargs['timeout'], 2)

    def test_connection_failure_falls_back_to_distinct_safe_pins_with_remaining_time(self):
        answers = [(10, 1, 6, '', (ip, 8080, 0, 0)) for ip in (
            '0:0:0:0:0:0:0:1', '::1', '::ffff:169.254.1.2', '::', 'fe80::1', '::ffff:127.0.0.1')]
        now = [100.0]
        attempts = []

        def curl(command, **kwargs):
            attempts.append((command[command.index('--connect-to') + 1], kwargs['timeout'],
                             float(command[command.index('-m') + 1]), command[-1]))
            now[0] += 1
            if len(attempts) == 1:
                return subprocess.CompletedProcess(command, 7, '000 1')
            return subprocess.CompletedProcess(command, 0, '200 1')

        url = 'http://localhost:8080/'
        with patch('time.monotonic', side_effect=lambda: now[0]), patch('socket.getaddrinfo', return_value=answers), \
                patch('subprocess.run', curl):
            self.assertEqual(self.probes(url), [url + ' 200 1'])
            self.assertEqual(attempts, [('::[::1]:8080', 5, 5, url), ('::127.0.0.1:8080', 4, 4, url)])

    def test_http_response_tls_error_and_timeout_stop_fallback(self):
        answers = [(10, 1, 6, '', ('::1', 443, 0, 0)), (2, 1, 6, '', ('127.0.0.1', 443))]
        url = 'https://localhost/'
        for code in (0, 60, 28, 52):
            with self.subTest(code=code), patch('socket.getaddrinfo', return_value=answers), \
                    patch('subprocess.run', return_value=subprocess.CompletedProcess([], code, '503 0.1')) as curl:
                self.assertEqual(self.probes(url), [url + (' 000 0' if code else ' 503 0.1')])
                curl.assert_called_once()

    def test_blocked_addresses_never_reach_curl(self):
        urls = ['http://' + host + '/' for host in (
            '2852039166', '0xa9fea9fe', '0251.0376.1.2', '169.254.1', '0', '[::]',
            '[fe80::1]', '[febf:0:0:0:0:0:0:1]', '[::ffff:a9fe:102]', '[::ffff:0.0.0.0]')]
        with patch('subprocess.run') as curl:
            self.assertCountEqual(self.probes(*urls), [url + ' 000 0' for url in urls])
            curl.assert_not_called()
            with patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('169.254.1.2', 80))]):
                self.assertEqual(self.probes('http://nas.lan/'), ['http://nas.lan/ 000 0'])
                curl.assert_not_called()

    def test_curl_uses_checked_address_once_despite_proxy_config_and_globs(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.headers['Host'], self.path))
                self.send_response_only(204)
                self.end_headers()

        with HTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as home:
            Thread(target=server.serve_forever, daemon=True).start()
            authority = f'nas.invalid:{server.server_port}'
            url = f'http://{authority}/{{a,b}}?x=@other'
            pathlib.Path(home, '.curlrc').write_text('invalid-option\n')
            env = {'CURL_HOME': home, 'http_proxy': 'http://127.0.0.1:1', 'no_proxy': '', 'NO_PROXY': ''}
            answers = [(2, 1, 6, '', server.server_address)]
            try:
                with patch.dict(os.environ, env), patch('socket.getaddrinfo', return_value=answers) as lookup:
                    self.assertTrue(self.probes(url)[0].startswith(url + ' 204 '))
                    lookup.assert_called_once()
                    self.assertEqual(lookup.call_args.args[0], 'nas.invalid')
            finally:
                server.shutdown()
            self.assertEqual(requests, [(authority, '/{a,b}?x=@other')])

class Helpers(unittest.TestCase):
    def test_compose_discovery_excludes_archives_and_never_emits_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            base=pathlib.Path(temp); projects=base/'projects'; tools=base/'bin'; tools.mkdir(); projects.mkdir()
            for name in ['web','_archive/old','_backups/old','startup','.hidden/old']:
                folder=projects/name;folder.mkdir(parents=True);(folder/'compose.yaml').write_text('services: {}')
            docker=tools/'docker'
            docker.write_text('#!'+sys.executable+'\nimport json,os\nprint(json.dumps({"name":os.path.basename(os.getcwd()),"services":{"web":{"image":"nginx:alpine","environment":{"SECRET":"must-never-appear"}}}}))\n');docker.chmod(0o755)
            result=subprocess.run([sys.executable,str(ROOT/'contents/scripts/discover_compose.py'),str(projects)],env={**os.environ,'PATH':str(tools)+os.pathsep+os.environ['PATH']},capture_output=True,text=True,check=True)
            data=json.loads(result.stdout);self.assertEqual([s['project'] for s in data['services']],['web']);self.assertEqual(data['errors'],[]);self.assertNotIn('must-never-appear',result.stdout);self.assertNotIn('environment',result.stdout)
    def test_discovery_keeps_order_and_reports_each_failing_project(self):
        with tempfile.TemporaryDirectory() as temp:
            base=pathlib.Path(temp); projects=base/'projects'; tools=base/'bin'; tools.mkdir(); projects.mkdir()
            for name in ['a','b','c']:
                (projects/name).mkdir(); (projects/name/'compose.yaml').write_text('services: {}')
            docker=tools/'docker'
            docker.write_text('#!'+sys.executable+'\nimport json,os,sys\nn=os.path.basename(os.getcwd())\nif n=="b": sys.exit(1)\nprint(json.dumps({"name":n,"services":{"web":{"image":"x"}}}))\n');docker.chmod(0o755)
            result=subprocess.run([sys.executable,str(ROOT/'contents/scripts/discover_compose.py'),str(projects)],env={**os.environ,'PATH':str(tools)+os.pathsep+os.environ['PATH']},capture_output=True,text=True,check=True)
            data=json.loads(result.stdout);self.assertEqual([s['project'] for s in data['services']],['a','c']);self.assertEqual(len(data['errors']),1);self.assertIn('/b/',data['errors'][0])
    def test_registry_metadata_retains_downloads_and_explicit_missing_values(self):
        response={'results':[{'repo_name':'library/nginx','star_count':42,'pull_count':123456,'is_official':True},{'repo_name':'example/web'}]}
        stream=io.StringIO()
        with patch('urllib.request.urlopen',return_value=io.StringIO(json.dumps(response))),patch.object(sys,'argv',['search_images.py','nginx']),contextlib.redirect_stdout(stream):
            runpy.run_path(str(ROOT/'contents/scripts/search_images.py'),run_name='__main__')
        data=json.loads(stream.getvalue());self.assertEqual(data[0]['pulls'],123456);self.assertTrue(data[0]['official']);self.assertIsNone(data[1]['pulls'])
    def test_event_wait_returns_the_first_event_quiet_timeout_and_failure(self):
        helper=str(ROOT/'contents/scripts/wait_events.py')
        def wait(seconds,cmd): return subprocess.run([sys.executable,'-I',helper,str(seconds),cmd],capture_output=True,text=True,timeout=20)
        event=wait(10,'echo start; echo die; sleep 30');self.assertEqual((event.returncode,event.stdout),(0,'start\n'))
        quiet=wait(1,'sleep 30');self.assertEqual((quiet.returncode,quiet.stdout),(0,''))
        failed=wait(10,'echo cannot connect >&2; exit 3');self.assertEqual(failed.returncode,3);self.assertIn('cannot connect',failed.stderr)
if __name__=='__main__':unittest.main()
