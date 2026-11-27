"""Run the included CAD PDF examples against a local API; no mock model is used."""

import argparse
import json
import sys
import time
import uuid
import zipfile
from pathlib import Path
from urllib import request


EXAMPLES = Path(__file__).resolve().parent
OPENER = request.build_opener(request.ProxyHandler({}))
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def get(url: str) -> bytes:
    with OPENER.open(url, timeout=30) as response:
        return response.read()


def submit(url: str, fields: dict[str, str], files: dict[str, Path]) -> dict:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            f'{value}\r\n'.encode()
        )
    for name, path in files.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{path.name}"\r\nContent-Type: application/pdf\r\n\r\n'.encode()
        )
        parts.extend((path.read_bytes(), b'\r\n'))
    parts.append(f'--{boundary}--\r\n'.encode())
    call = request.Request(
        url, data=b''.join(parts),
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'},
    )
    with OPENER.open(call, timeout=30) as response:
        return json.load(response)


def wait_for_job(url: str, timeout: int) -> dict:
    deadline = time.monotonic() + timeout
    previous = ''
    while time.monotonic() < deadline:
        status = json.loads(get(url))
        if status.get('progress') != previous:
            previous = status.get('progress', '')
            print(previous, flush=True)
        if status['status'] == 'done':
            return status
        if status['status'] == 'error':
            raise RuntimeError(status.get('error', 'The API job failed'))
        time.sleep(1)
    raise TimeoutError(f'Job did not finish within {timeout} seconds')


def run_compare(base_url: str, output: Path, use_ai: bool) -> None:
    fields = {'explain': 'true', 'prompt': 'Focus on hole diameters and slot dimensions.'} if use_ai else {}
    job_id = submit(
        base_url + '/process', fields,
        {'file1': EXAMPLES / 'plate_A.pdf', 'file2': EXAMPLES / 'plate_B.pdf'},
    )['job_id']
    status = wait_for_job(base_url + '/status/' + job_id, 900)
    archive_path = output / 'results.zip'
    archive_path.write_bytes(get(base_url + '/result/' + job_id))
    with zipfile.ZipFile(archive_path) as archive:
        expected = {'comparison.pdf', 'output_a.pdf', 'output_b.pdf'}
        assert expected <= set(archive.namelist()), 'The comparison ZIP is incomplete'
        for name in expected | ({'changes.md'} if use_ai else set()):
            (output / name).write_bytes(archive.read(name))
    (output / 'status.json').write_text(json.dumps(status, indent=2), encoding='utf-8')
    print(f'Comparison saved in {output}')
    if use_ai:
        print(f"AI explanation: {status['explanation_status']}")
        print((output / 'changes.md').read_text(encoding='utf-8'))
        if status['explanation_status'] != 'ready':
            raise RuntimeError(f"The model explanation is {status['explanation_status']}; visual results were saved in {output}")


def run_ask(base_url: str, output: Path) -> None:
    job_id = submit(
        base_url + '/ask', {'question': 'What is the H4 hole diameter, and where is it shown?'},
        {'file': EXAMPLES / 'plate_B.pdf'},
    )['job_id']
    status = wait_for_job(base_url + '/ask/status/' + job_id, 300)
    for name in ('source.pdf', 'marked.pdf', 'evidence.png', 'answer.json'):
        (output / name).write_bytes(get(base_url + '/ask/file/' + job_id + '/' + name))
    (output / 'status.json').write_text(json.dumps(status, indent=2), encoding='utf-8')
    print(f"Model answer: {status['result']['answer']}")
    print(f'Ask result saved in {output}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('compare', 'ask'), default='compare')
    parser.add_argument('--ai', action='store_true', help='Request a model explanation for Compare')
    parser.add_argument('--base-url', default='http://localhost:8000')
    parser.add_argument('--output', type=Path, help='Output directory under examples/output/ by default')
    args = parser.parse_args()
    if args.ai and args.mode != 'compare':
        parser.error('--ai is only used with --mode compare')
    folder = 'compare-ai' if args.mode == 'compare' and args.ai else args.mode
    output = args.output or EXAMPLES / 'output' / folder
    output.mkdir(parents=True, exist_ok=True)
    base_url = args.base_url.rstrip('/')
    try:
        if args.mode == 'compare':
            run_compare(base_url, output, args.ai)
        else:
            run_ask(base_url, output)
    except (OSError, RuntimeError, TimeoutError) as error:
        parser.exit(1, f'Demo failed: {error}\n')


if __name__ == '__main__':
    main()
