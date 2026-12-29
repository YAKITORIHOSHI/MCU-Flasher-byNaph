#!/usr/bin/env python3
"""Package committed sources, selected Windows installers and private Windows Python.

Uses only the standard library. Never cleans or modifies the working runtime,
settings, sketches or caches. Run with Python 3.10+ from either supported host.
Project files sit directly at the ZIP root, without a checkout-name wrapper.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT))
from src.modules.application_sources import MANIFEST as SOURCE_MANIFEST, manifest_bytes
from src.modules.windows_virtualenv import QT_DEBUG_ONLY
EXCLUDED = {'.git', '.venv-linux', '.venv-macos', '.venv', 'env', '_python', '.ubuntu-tools', '.macos-tools', '.ai-agents',
            '.mcu_flasher_build_cache', '.mcu_ai_edits', '.pio', '.vscode',
            '.clangd', '.opencode', 'temp', 'logs', 'test', 'tests', '__pycache__'}
STATE_NAMES = {'.mcu_gui_config.json', 'gui_config.json', 'dbs_notif.json',
               'arduino_browser_settings.json', 'arduino_cli_path.txt',
               '.owner_config.json', '.owner_tickets.json', '.mcu_cloud_link.json'}
# The current Python application is the shipping product. The Rust prototype
# and its audit evidence, like the Android app (released as its own APK), stay outside its ZIP.
DEVELOPER_ROOTS = frozenset({'desktop', 'audit', 'MCU_Flasher_APK'})
# Python's embeddable package (its python314.zip unpacked as Lib, which python314._pth names): it has
# no venv or ensurepip, and its standard library may be compiled only (STDLIB_MODULES).
REQUIRED_RUNTIME = ('python.exe', 'pythonw.exe', 'python3.dll', 'python314.dll',
                    'vcruntime140.dll', 'vcruntime140_1.dll',
                    'Lib/site-packages/shiboken6/Shiboken.pyd',
                    'Lib/site-packages/PySide6/plugins/platforms/qwindows.dll',
                    *(f'Lib/site-packages/PySide6/{name}.pyd' for name in (
                        'QtCore', 'QtGui', 'QtSvg', 'QtNetwork', 'QtWebChannel', 'QtWebEngineCore',
                        'QtWebEngineWidgets')),
                    'Lib/site-packages/PySide6/QtWebEngineProcess.exe',
                    'Lib/site-packages/PySide6/QtWidgets.pyd')
STDLIB_MODULES = ('Lib/os', 'Lib/encodings/__init__', 'Lib/site')
BUNDLED_REVISION = 'src/dbs/source_revision.json'


def debug_only_runtime_file(name: str) -> bool:
    """Files only a debugger or a debug build of Qt reads: never loaded by the shipped app.

    ``.pdb`` holds debug symbols. Release QtWebEngine loads ``*.pak`` and
    ``v8_context_snapshot.bin``; their ``.debug`` twins belong to debug Qt builds.
    ``.obj`` are compiler leftovers in PySide6's wheel; at 181 characters they
    pushed extraction past Explorer's 260-character limit, leaving Qt incomplete.
    """
    return name.lower().endswith(QT_DEBUG_ONLY)
REQUIRED_LAUNCHERS = ('LAUNCHER/WINDOWS.exe', 'LAUNCHER/UBUNTU', 'LAUNCHER/UBUNTU_ARM64',
                      'LAUNCHER/FEDORA', 'LAUNCHER/FEDORA_ARM64',
                      'LAUNCHER/LINUX_MINT', 'LAUNCHER/README.md')
REQUIRED_LITE_ENTRIES = ('LITE-MODE/UBUNTU', 'LITE-MODE/UBUNTU_ARM64', 'LITE-MODE/run.sh')
# The Simulator's programs, and what its setup unpacks instead of downloading.
SIMULATOR_LAUNCHERS = ('SIMULATOR/UBUNTU', 'SIMULATOR/LINUX_MINT', 'SIMULATOR/FEDORA', 'SIMULATOR/run.sh')
REQUIRED_SIMULATOR_ENTRIES = (*SIMULATOR_LAUNCHERS, 'SIMULATOR/WINDOWS.exe', 'SIMULATOR/prebuilt/qemu-linux-amd64.zip',
                              'SIMULATOR/prebuilt/qemu-windows-amd64.zip', 'SIMULATOR/prebuilt/microbit.zip',
                              'SIMULATOR/prebuilt/micropython.zip')


def validate_launcher_entries(entries):
    """Check the portable entry folder inside the actual release archive."""
    if set(entries) != set(REQUIRED_LAUNCHERS):
        raise RuntimeError('Release launcher folder must contain exactly the named executable entries and README.')
    for name in REQUIRED_LAUNCHERS:
        if name not in entries or not entries[name][0]:
            raise RuntimeError(f'Missing release launcher entry: {name}')
        data, mode = entries[name]
        if not name.endswith(('.exe', '.md')) and mode & 0o111 != 0o111:
            raise RuntimeError(f'Release launcher must remain executable: {name}')
    if any(name.startswith('LAUNCHER/') and name.endswith('.desktop') for name in entries):
        raise RuntimeError('Release launcher folder must contain direct executables, without .desktop entries.')
    for name, cpu in (('UBUNTU', 62), ('UBUNTU_ARM64', 183), ('FEDORA', 62),
                      ('FEDORA_ARM64', 183), ('LINUX_MINT', 62)):
        raw = entries['LAUNCHER/' + name][0]
        if (len(raw) < 64 or raw[:7] != b'\x7fELF\x02\x01\x01'
                or int.from_bytes(raw[16:18], 'little') not in (2, 3)
                or int.from_bytes(raw[18:20], 'little') != cpu):
            raise RuntimeError(f'Invalid native Linux launcher: {name}')
    windows = entries['LAUNCHER/WINDOWS.exe'][0]
    offset = int.from_bytes(windows[60:64], 'little') if len(windows) >= 64 else 0
    if (windows[:2] != b'MZ' or offset < 64 or offset + 96 > len(windows)
            or windows[offset:offset + 4] != b'PE\0\0'
            or int.from_bytes(windows[offset + 4:offset + 6], 'little') != 0x14c
            or int.from_bytes(windows[offset + 24:offset + 26], 'little') != 0x10b
            or int.from_bytes(windows[offset + 92:offset + 94], 'little') != 2):
        raise RuntimeError('Invalid Windows GUI launcher executable.')


def validate_lite_entries(entries):
    """Check the Lite workbench launchers keep their native bits in the release archive."""
    missing = set(REQUIRED_LITE_ENTRIES) - set(entries)
    if missing:
        raise RuntimeError(f'Missing Lite launcher entry: {sorted(missing)[0]}')
    for name, cpu in (('LITE-MODE/UBUNTU', 62), ('LITE-MODE/UBUNTU_ARM64', 183)):
        raw, mode = entries[name]
        if mode & 0o111 != 0o111:
            raise RuntimeError(f'Lite launcher must remain executable: {name}')
        if (len(raw) < 64 or raw[:7] != b'\x7fELF\x02\x01\x01'
                or int.from_bytes(raw[16:18], 'little') not in (2, 3)
                or int.from_bytes(raw[18:20], 'little') != cpu):
            raise RuntimeError(f'Invalid native Lite launcher: {name}')
    if entries['LITE-MODE/run.sh'][1] & 0o111 != 0o111:
        raise RuntimeError('Lite runner must remain executable: LITE-MODE/run.sh')


def validate_simulator_entries(entries):
    """Check the Simulator's programs (AMD64 only) and its bundled emulators in the release archive."""
    missing = set(REQUIRED_SIMULATOR_ENTRIES) - set(entries)
    if missing:
        raise RuntimeError(f'Missing Simulator entry: {sorted(missing)[0]}')
    for name in SIMULATOR_LAUNCHERS:
        raw, mode = entries[name]
        if mode & 0o111 != 0o111:
            raise RuntimeError(f'Simulator launcher must remain executable: {name}')
        if not name.endswith('.sh') and (raw[:7] != b'\x7fELF\x02\x01\x01' or int.from_bytes(raw[18:20], 'little') != 62):
            raise RuntimeError(f'Invalid native Simulator launcher: {name}')
    windows = entries['SIMULATOR/WINDOWS.exe'][0]
    offset = int.from_bytes(windows[60:64], 'little')
    if (windows[:2] != b'MZ' or windows[offset:offset + 6] != b'PE\0\0\x64\x86'
            or int.from_bytes(windows[offset + 92:offset + 94], 'little') != 2):
        raise RuntimeError('Invalid Simulator launcher for Windows.')


def bundled_revision_entry(commit, committed_at=''):
    """Let the installed copy recognize its own commit, so a first launch never downgrades it.

    The commit date lets the updater still judge this copy if GitHub cannot compare its
    commit, which happened when a release recorded a commit that was amended before pushing.
    """
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise RuntimeError(f'Invalid release commit: {commit}')
    record = {'repository': 'YAKITORIHOSHI/MCU-Flasher-byNaph', 'commit': commit}
    if committed_at:
        if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', committed_at):
            raise RuntimeError(f'Invalid release commit date: {committed_at}')
        record['committed_at'] = committed_at
    return json.dumps(record, indent=2).encode('ascii') + b'\n'


def commit_date(commit):
    """The commit's committer date in the fixed-width UTC form GitHub reports."""
    seconds = int(subprocess.check_output(['git', 'show', '-s', '--format=%ct', commit], cwd=ROOT).decode().strip())
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(seconds))


def digest_file(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def plain_path(path):
    attributes = path.lstat()
    if stat.S_ISLNK(attributes.st_mode) or getattr(attributes, 'st_reparse_tag', 0):
        raise RuntimeError(f'Redirected release input refused: {path}')
    return attributes


def include_committed_source(name):
    """Classify archive entries without silently hiding accidental user state."""
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts:
        raise RuntimeError(f'Unsafe source entry: {path}')
    if name in {'MCU_Flasher', 'MCU_Flasher-arm64', 'MCU_Flasher.exe', 'MCU Flasher.desktop'}:
        raise RuntimeError(f'Duplicate root launcher must be removed: {name}')
    if path.parts[:2] == ('src', 'python-runtime'):
        return True  # Python's embeddable package (sourceless .pyc included), which run.vbs copies to src/_python.
    if path.parts[:2] == ('src', '_python'):
        return False  # The live runtime: windows_runtime_files() packs the folder, with its packages.
    if path.parts and path.parts[0] in DEVELOPER_ROOTS:
        return False
    if any(part in EXCLUDED for part in path.parts):
        raise RuntimeError(f'Generated or protected source entry: {path}')
    if path.name in STATE_NAMES or path.suffix in ('.pyc', '.pyo'):
        raise RuntimeError(f'Personal state in committed sources: {path}')
    return True


def windows_runtime_files():
    """Inventory the whole private distribution without following redirected paths."""
    runtime = ROOT / 'src/_python'
    for path in (ROOT / 'src', runtime):
        if not stat.S_ISDIR(plain_path(path).st_mode):
            raise RuntimeError(f'Private Windows runtime directory is missing: {path}')
    result = []
    def traversal_error(error):
        raise error

    for folder, directories, names in os.walk(runtime, followlinks=False, onerror=traversal_error):
        # Git leaves Lib/venv out of the committed runtime. With its starter programs in the ZIP, virtualenv
        # makes environments without their own Python (windows_virtualenv.give_own_interpreter).
        directories[:] = [name for name in directories if Path(folder) / name != runtime / 'Lib/venv']
        for name in sorted(directories):
            plain_path(Path(folder) / name)
        for name in sorted(names):
            if debug_only_runtime_file(name):
                continue
            path = Path(folder) / name
            attributes = plain_path(path)
            if not stat.S_ISREG(attributes.st_mode):
                raise RuntimeError(f'Nonregular runtime file refused: {path}')
            result.append(path)
    relative = {path.relative_to(runtime).as_posix() for path in result}
    missing = set(REQUIRED_RUNTIME) - relative
    missing |= {f'{name}.py' for name in STDLIB_MODULES if not {f'{name}.py', f'{name}.pyc'} & relative}
    if missing:
        raise RuntimeError(f'Incomplete private Windows runtime: {sorted(missing)}')
    for name in ('python.exe', 'pythonw.exe', 'python3.dll', 'python314.dll'):
        with (runtime / name).open('rb') as stream:
            header = stream.read(64)
            if header[:2] != b'MZ' or len(header) != 64:
                raise RuntimeError(f'Invalid Windows runtime executable: {name}')
            stream.seek(int.from_bytes(header[60:64], 'little'))
            pe = stream.read(6)
            if pe[:4] != b'PE\0\0' or int.from_bytes(pe[4:6], 'little') != 0x8664:
                raise RuntimeError(f'Windows runtime must be x64: {name}')
    return sorted(result)


def committed_installer_receipts(commit):
    """Read LFS identities from Git blobs even when git archive smudges them."""
    records = subprocess.check_output(['git','ls-tree','-r','-l','-z',commit,'--','installers'],cwd=ROOT)
    receipts = {}
    for record in records.split(b'\0'):
        if not record:
            continue
        metadata, name = record.split(b'\t',1)
        _mode, kind, identity, size = metadata.split()
        if kind != b'blob' or int(size) > 1024:
            continue
        data = subprocess.check_output(['git','cat-file','blob',identity.decode('ascii')],cwd=ROOT)
        if not data.startswith(b'version https://git-lfs.github.com/spec/v1\n'):
            continue
        match = re.fullmatch(rb'version https://git-lfs.github.com/spec/v1\n'
                             rb'oid sha256:([a-f0-9]{64})\nsize ([0-9]+)\n',data)
        if match is None:
            raise RuntimeError('Invalid committed installer LFS receipt: '+name.decode('utf-8'))
        receipts[name.decode('utf-8')] = (match[1].decode('ascii'),int(match[2]))
    return receipts


def build(output, report_dir):
    runtime_files = windows_runtime_files()  # Refuse omission before creating any ZIP.
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip()
    committed_at = commit_date(commit)
    installer_receipts = committed_installer_receipts(commit)
    output = output or ROOT / f'MCU-Flasher-{commit[:7]}-fresh.zip'
    if output.exists():
        raise FileExistsError(f'Release output already exists: {output}')
    report_dir.mkdir(parents=True, exist_ok=True)
    entries, installers, normalizations, seen = [], [], [], set()
    omissions = {name: {'committed_files': 0, 'committed_bytes': 0}
                 for name in sorted(DEVELOPER_ROOTS)}

    def info_for(name, mode):
        if name.casefold() in seen:
            raise RuntimeError(f'Windows case collision in release: {name}')
        seen.add(name.casefold())
        info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
        info.create_system = 3
        info.external_attr = (stat.S_IFREG | mode) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        return info

    def add_local(bundle, path, mode, expected=None):
        name = path.relative_to(ROOT).as_posix()
        before = plain_path(path)
        digest = hashlib.sha256()
        size = 0
        with path.open('rb') as source, bundle.open(info_for(name, mode), 'w', force_zip64=True) as dest:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
                dest.write(chunk)
                size += len(chunk)
        after = plain_path(path)
        fingerprint = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
        if fingerprint(before) != fingerprint(after) or size != before.st_size:
            raise RuntimeError(f'Release input changed during packaging: {name}')
        if expected and (digest.hexdigest(), size) != expected:
            raise RuntimeError(f'Installer does not match its committed LFS receipt: {name}')
        entry = {'path': name, 'sha256': digest.hexdigest(), 'size': size, 'mode': oct(mode)}
        entries.append(entry)
        return entry

    with tempfile.TemporaryDirectory(prefix='release-', dir=report_dir) as staging:
        temporary = Path(staging) / 'release.zip'
        # The commit's export attributes select the same installers as GitHub source downloads.
        process = subprocess.Popen(['git', 'archive', '--format=tar', commit], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=process.stdout, mode='r|') as archive, zipfile.ZipFile(
                    temporary, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
                for member in archive:
                    path = PurePosixPath(member.name)
                    if member.name in {BUNDLED_REVISION, SOURCE_MANIFEST}:
                        continue
                    if not include_committed_source(member.name):
                        if member.isfile() and path.parts[0] in omissions:
                            omissions[path.parts[0]]['committed_files'] += 1
                            omissions[path.parts[0]]['committed_bytes'] += member.size
                        continue
                    if member.isdir():
                        continue
                    if not member.isfile():
                        raise RuntimeError(f'Nonregular committed file: {path}')
                    data = archive.extractfile(member).read()
                    mode = 0o755 if member.mode & 0o111 else 0o644
                    if member.name in installer_receipts:
                        installers.append(add_local(bundle, ROOT / member.name, mode,
                                                    installer_receipts[member.name]))
                    elif data.startswith(b'version https://git-lfs.github.com/spec/v1\n'):
                        raise RuntimeError(f'Unrecognized LFS asset: {path}')
                    else:
                        if path.suffix == '.vbs':
                            data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
                            normalizations.append(member.name)
                        bundle.writestr(info_for(member.name, mode), data)
                        entries.append({'path': member.name, 'sha256': hashlib.sha256(data).hexdigest(),
                                        'size': len(data), 'mode': oct(mode)})
                revision = bundled_revision_entry(commit, committed_at)
                bundle.writestr(info_for(BUNDLED_REVISION, 0o644), revision)
                entries.append({'path': BUNDLED_REVISION, 'sha256': hashlib.sha256(revision).hexdigest(),
                                'size': len(revision), 'mode': oct(0o644)})
                inventory_data = manifest_bytes(commit, committed_at, [entry['path'] for entry in entries])
                bundle.writestr(info_for(SOURCE_MANIFEST, 0o644), inventory_data)
                entries.append({'path': SOURCE_MANIFEST, 'sha256': hashlib.sha256(inventory_data).hexdigest(),
                                'size': len(inventory_data), 'mode': oct(0o644)})
                print(f'Adding {len(runtime_files)} private Windows runtime files...', flush=True)
                for path in runtime_files:
                    add_local(bundle, path, 0o644)
            if process.wait(timeout=30):
                raise RuntimeError(process.stderr.read().decode(errors='replace'))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            process.stdout.close()
            process.stderr.close()

        print('Verifying every archived file and the native launchers...', flush=True)
        with zipfile.ZipFile(temporary) as bundle:
            inventory = bundle.infolist()
            if (len(inventory) != len(entries)
                    or {item.filename for item in inventory} != {entry['path'] for entry in entries}):
                raise RuntimeError('Unexpected release entries; project files must be at the ZIP root.')
            for entry in entries:
                archived = bundle.getinfo(entry['path'])
                if (archived.file_size != entry['size']
                        or (archived.external_attr >> 16) != (stat.S_IFREG | int(entry['mode'], 8))):
                    raise RuntimeError(f"Archive size or permissions changed: {entry['path']}")
                digest = hashlib.sha256()
                with bundle.open(archived) as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(chunk)
                if digest.hexdigest() != entry['sha256']:
                    raise RuntimeError(f"Archive bytes changed: {entry['path']}")
            launcher_entries = {}
            lite_entries = {}
            simulator_entries = {}
            for item in inventory:
                if item.filename.startswith('LAUNCHER/'):
                    launcher_entries[item.filename] = bundle.read(item), (item.external_attr >> 16) & 0o777
                elif item.filename in REQUIRED_LITE_ENTRIES:
                    lite_entries[item.filename] = bundle.read(item), (item.external_attr >> 16) & 0o777
                elif item.filename in REQUIRED_SIMULATOR_ENTRIES:
                    simulator_entries[item.filename] = bundle.read(item), (item.external_attr >> 16) & 0o777
            validate_launcher_entries(launcher_entries)
            validate_lite_entries(lite_entries)
            validate_simulator_entries(simulator_entries)
            # Updates are always on; the key stays false for older Bootstraps that still read it.
            if json.loads(bundle.read('src/dbs/bootstrap_config.json')) != {'skip_updates': False}:
                raise RuntimeError('The committed Bootstrap defaults are not fresh.')
            if json.loads(bundle.read(BUNDLED_REVISION)).get('commit') != commit:
                raise RuntimeError('The release does not record the commit it was built from.')
        if runtime_files != windows_runtime_files():
            raise RuntimeError('Private Windows runtime inventory changed during packaging.')
        runtime_entries = {item['path']: item for item in entries if item['path'].startswith('src/_python/')}
        for path in runtime_files:
            if digest_file(path) != runtime_entries[path.relative_to(ROOT).as_posix()]['sha256']:
                raise RuntimeError(f'Private Windows runtime changed during verification: {path}')
        try:
            temporary.chmod(0o644)
        except OSError as error:
            # SMB/GVfs may expose synthetic host modes. ZIP entry permissions
            # were independently verified above; only this scratch file's
            # unsupported mode change is optional.
            if (error.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS)
                    and getattr(error, 'winerror', None) != 50):
                raise
        # Exclusive creation also works across drives and on exFAT. If publication
        # fails, remove only the partial file this attempt actually created.
        identity = None
        try:
            with output.open('xb') as destination, temporary.open('rb') as source:
                identity = os.fstat(destination.fileno())
                shutil.copyfileobj(source, destination, length=1024 * 1024)
            if digest_file(output) != digest_file(temporary):
                raise RuntimeError('Release output changed during publication.')
        except BaseException:
            if identity is not None:
                try:
                    if os.path.samestat(identity, output.lstat()):
                        output.unlink()
                except FileNotFoundError:
                    pass
            raise

    manifest = {'commit': commit, 'committed_at': committed_at, 'archive': str(output), 'bytes': output.stat().st_size,
                'sha256': digest_file(output), 'files': len(entries),
                'archive_layout': 'project-files-at-root',
                'windows_private_runtime_files': len(runtime_files),
                'windows_private_runtime_bytes': sum(item['size'] for item in runtime_entries.values()),
                'verified_lfs_installers': installers, 'windows_crlf_entries': normalizations,
                'omitted_developer_roots': omissions,
                'ubuntu_launcher_cpu_and_permissions_verified': True,
                'bootstrap_default': {'skip_updates': False}, 'entries': entries}
    (report_dir / 'release-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in manifest.items() if key != 'entries'}, indent=2))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='New ZIP path; existing files are never overwritten.')
    parser.add_argument('--report-dir', type=Path, default=ROOT / 'temp/audit/release',
                        help='Audit/scratch directory; defaults to temp/audit/release.')
    args = parser.parse_args()
    build(args.output.absolute() if args.output else None, args.report_dir.absolute())


if __name__ == '__main__':
    main()
