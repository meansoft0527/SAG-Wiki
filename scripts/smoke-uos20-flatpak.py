#!/usr/bin/env python3
"""Exercise the final desktop and CLI in distinct Flatpak PID namespaces."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


def main():
    # Home is shared by the manifest; /tmp is private to each Flatpak instance.
    with tempfile.TemporaryDirectory(prefix='sag-flatpak-smoke-', dir=Path.home()) as temporary:
        data = Path(temporary) / 'data'
        base = ['flatpak', 'run', '--user', '--branch=uos20-x64', f'--env=SAG_DATA_DIR={data}']

        def cli(*args):
            output = subprocess.check_output([*base, '--command=sag-cli', 'com.sag.desktop', *args],
                                             text=True, timeout=45)
            return json.loads(output)

        with (Path(temporary) / 'desktop.log').open('w+') as log:
            process = subprocess.Popen([*base, 'com.sag.desktop'], stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    assert process.poll() is None, 'Flatpak desktop exited at startup'
                    window = subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', '^SAG Wiki'],
                                            capture_output=True)
                    if window.returncode == 0 and (data / 'sag-service.json').is_file():
                        break
                    time.sleep(0.5)
                else:
                    raise AssertionError('Desktop window or managed service did not become ready')
                endpoint = json.loads((data / 'sag-service.json').read_text())
                one = cli('service', 'status')
                two = cli('service', 'status')
                assert endpoint['pid'] == one['pid'] == two['pid'], 'CLI launches replaced the desktop service'
                assert one['build_id'] == two['build_id']
                # Verify the installed host launcher also selects the same data
                # directory and service instead of leaking a GNU ELF to UOS.
                launcher = Path.home() / '.local/bin/sag'
                assert launcher.read_bytes().startswith(b'#!/bin/sh\n')
                result = subprocess.check_output([str(launcher), 'service', 'status'],
                                                 env={**os.environ, 'SAG_DATA_DIR': str(data)},
                                                 text=True, timeout=45)
                assert json.loads(result)['pid'] == endpoint['pid']
                print('Flatpak desktop, separate CLI launches and the host launcher share one authenticated service.')
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read())
                raise
            finally:
                subprocess.run(['flatpak', 'kill', 'com.sag.desktop'], capture_output=True, timeout=15)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == '__main__':
    main()
