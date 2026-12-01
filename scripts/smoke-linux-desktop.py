#!/usr/bin/env python3
"""Check the installed ARM64 desktop window and its managed service under Xvfb."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time


with tempfile.TemporaryDirectory(prefix='sag-desktop-smoke-') as temporary:
    data = Path(temporary) / 'data'
    with (Path(temporary) / 'desktop.log').open('w+') as log:
        process = subprocess.Popen(['/usr/bin/sag-desktop'], start_new_session=True,
                                   env={**os.environ, 'SAG_DATA_DIR': str(data)},
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                assert process.poll() is None, 'Installed desktop exited during startup'
                window = subprocess.run(['xdotool', 'search', '--onlyvisible', '--pid', str(process.pid),
                                         '--name', 'SAG Wiki'], capture_output=True)
                if window.returncode == 0 and (data / 'sag-service.json').is_file():
                    print('Installed ARM64 desktop opened its window and started the managed service.')
                    break
                time.sleep(0.5)
            else:
                raise AssertionError('Desktop window or managed service did not become ready')
        except Exception:
            log.flush()
            log.seek(0)
            print(log.read())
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
