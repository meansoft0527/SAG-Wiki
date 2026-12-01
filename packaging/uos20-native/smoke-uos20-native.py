#!/usr/bin/env python3
"""Run the actual installed private-runtime CLI, QPDF and desktop as a normal user."""
import json
import os
import runpy
from pathlib import Path
import signal
import subprocess
import tempfile
import time

def process_args():
    result = []
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            result.append(path.read_bytes().replace(b'\0', b' ').decode(errors='replace'))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
    return '\n'.join(result)


BASE = Path('/usr/lib/sag-wiki')
assert os.geteuid() != 0, 'WebKit sandbox smoke must run as a normal user'
assert 'WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS' not in os.environ
cli = BASE / 'usr/lib/SAG Wiki/bin/sag'
identity = json.loads(subprocess.check_output([str(cli), '--build-info'], text=True))
assert identity['channel'] == 'release'
subprocess.run([str(cli), '--help'], check=True, stdout=subprocess.DEVNULL)
subprocess.run([str(cli.parent / 'qpdf/bin/qpdf'), '--version'], check=True)
with tempfile.TemporaryDirectory(prefix='sag-uos-native-smoke-') as temp:
    data = Path(temp) / 'data'
    pdf = Path(temp) / 'probe.pdf'
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>', b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << >> >>']
    content = b'%PDF-1.4\n'
    offsets = [0]
    for index, value in enumerate(objects, 1):
        offsets.append(len(content))
        content += str(index).encode() + b' 0 obj\n' + value + b'\nendobj\n'
    xref = len(content)
    content += b'xref\n0 4\n0000000000 65535 f \n'
    content += b''.join(('%010d 00000 n \n' % offset).encode() for offset in offsets[1:])
    content += b'trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n' + str(xref).encode() + b'\n%%EOF\n'
    pdf.write_bytes(content)
    subprocess.run([str(cli.parent / 'qpdf/bin/qpdf'), '--check', str(pdf)], check=True)
    with (Path(temp) / 'desktop.log').open('w+') as log:
        process = subprocess.Popen(['/usr/bin/sag-desktop'], start_new_session=True,
                                   env={**os.environ, 'SAG_DATA_DIR': str(data)},
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                assert process.poll() is None, 'Desktop exited during startup'
                window = subprocess.run(['xdotool', 'search', '--onlyvisible', '--pid', str(process.pid), '--name', 'SAG Wiki'], stdout=subprocess.PIPE)
                names = process_args()
                if window.returncode == 0 and (data / 'sag-service.json').is_file() and '/wk/WebKitWebProcess' in names:
                    visual = runpy.run_path('/usr/local/bin/capture-x11.py')['capture']('/tmp/uos20-desktop-smoke.png')
                    if visual['distinct_sampled_colors'] < 64 or visual['blue_samples'] < 20:
                        time.sleep(1)
                        continue
                    endpoint = json.loads((data / 'sag-service.json').read_text())
                    assert endpoint, 'Empty backend endpoint'
                    backend = json.loads(subprocess.check_output([str(cli), 'service', 'status'], text=True, env={**os.environ, 'SAG_DATA_DIR': str(data)}))
                    assert backend, 'Managed backend RPC did not respond'
                    # Catch early renderer crashes, rather than accepting a blank GTK window.
                    time.sleep(5)
                    assert process.poll() is None
                    names = process_args()
                    assert '/wk/WebKitWebProcess' in names
                    log.flush(); log.seek(0)
                    output = log.read()
                    assert not any(error in output for error in ('GLIBC_', 'symbol lookup error', 'Failed to execute child process', 'bwrap:')), output
                    visual = runpy.run_path('/usr/local/bin/capture-x11.py')['capture']('/tmp/uos20-desktop-smoke.png')
                    assert visual['distinct_sampled_colors'] >= 64 and visual['blue_samples'] >= 20, 'First-run application UI did not become ready'
                    print('Rendered first-run UI:', visual)
                    print('PASS: release CLI, QPDF, desktop window, WebKit process and managed backend on old userspace')
                    offline_probe = Path('/usr/local/bin/offline-acceptance.py')
                    if offline_probe.is_file():
                        runpy.run_path(str(offline_probe))['verify'](data, Path(temp))
                    break
                time.sleep(1)
            else:
                raise AssertionError('Desktop, WebKit process or backend did not become ready')
        except Exception:
            log.flush(); log.seek(0); print(log.read())
            raise
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=10)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
