import ipaddress
import socket
import subprocess
import sys
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
from threading import Thread
from time import monotonic
from urllib.parse import urlsplit


def resolve(hostname, port, deadline):
    answers = Future()

    def lookup():
        try:
            answers.set_result(socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM))
        except (OSError, ValueError) as error:
            answers.set_exception(error)

    Thread(target=lookup, daemon=True).start()
    return answers.result(timeout=deadline - monotonic())


def candidates(answers):
    seen = set()
    for answer in answers:
        try:
            address = ipaddress.ip_address(answer[4][0])
        except ValueError:
            continue
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if address.is_link_local or address.is_unspecified or address in seen:
            continue
        seen.add(address)
        yield f'[{address}]' if address.version == 6 else str(address)


def probe(url):
    deadline = monotonic() + 5
    try:
        target = urlsplit(url)
        if target.scheme not in ('http', 'https') or not target.hostname or '%' in target.hostname:
            return '000 0'
        port = target.port if target.port is not None else (443 if target.scheme == 'https' else 80)
        if not port:
            return '000 0'
        for host in candidates(resolve(target.hostname, port, deadline)):
            remaining = deadline - monotonic()
            if remaining < 0.001:
                break
            result = subprocess.run([
                'curl', '--disable', '--globoff', '--noproxy', '*', '--connect-to', f'::{host}:{port}',
                '-s', '-o', '/dev/null', '-m', f'{remaining:.3f}', '-w', '%{http_code} %{time_total}', '--', url,
            ], capture_output=True, text=True, timeout=remaining)
            if result.returncode != 7:
                return result.stdout if result.returncode == 0 else '000 0'
        return '000 0'
    except (OSError, ValueError, TimeoutError, subprocess.TimeoutExpired):
        return '000 0'


if __name__ == '__main__':
    urls = sys.argv[1:]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, result in zip(urls, pool.map(probe, urls)):
            print(url, result)
