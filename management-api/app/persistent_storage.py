"""Administrator-managed /data volumes. Never store data in a release directory."""
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tarfile
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from . import core, project_rollback

ROOT = Path('/var/lib/gyulab/persistent-storage')
MAX_BYTES = 512 * 1024 * 1024
MAX_FILES = 20000
BACKUP_RE = re.compile(r'[0-9]{10,13}-[a-f0-9]{12}')


def identity(project):
    core.valid_project(project['name'])
    return hashlib.sha256(json.dumps([str(project['id']), project['name'],
                                     str(project['created_at'])]).encode()).hexdigest()[:24]


def folder(project):
    return ROOT / identity(project)


def atomic(path, value):
    fd, tmp = tempfile.mkstemp(prefix='.storage-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(value)
            os.fchmod(out.fileno(), 0o600)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def config(project):
    path = folder(project) / 'config.json'
    if not path.exists():
        return None
    if path.is_symlink():
        raise core.CoreError('Unsafe storage metadata')
    cfg = json.loads(path.read_text())
    if not re.fullmatch(r'gyulab-data-' + identity(project) + r'-[a-f0-9]{12}', cfg.get('volume', '')):
        raise core.CoreError('Storage identity mismatch')
    return cfg


@contextmanager
def locked():
    with open('/run/lock/gyulab-provision.lock', 'a') as lock:
        project_rollback.acquire_provision_lock(lock, wait_seconds=15)
        yield


def compose(project):
    if Path(project['path']) != Path('/srv/projects') / core.valid_project(project['name']):
        raise core.CoreError('Project registry path mismatch')
    path = Path(project['path']) / 'compose.yaml'
    if not project_rollback.trusted(path) or not path.is_file():
        raise core.CoreError('Unsafe managed compose file')
    args = ['docker', 'compose', '--project-directory', project['path'],
            '-f', str(path), '-p', 'gyulab-' + project['name']]
    return path, args


def app(project):
    _, args = compose(project)
    cid = core.command([*args, 'ps', '-a', '-q', 'app']).stdout.strip()
    if not re.fullmatch(r'[a-f0-9]{12,64}', cid):
        raise core.CoreError('An existing application container is required')
    info = json.loads(core.command(['docker', 'inspect', cid]).stdout)[0]
    return cid, info


def assert_mount(project, info):
    cfg = config(project)
    if not cfg or not any(m.get('Type') == 'volume' and m.get('Name') == cfg['volume']
                          and m.get('Destination') == '/data' and m.get('RW')
                          for m in info.get('Mounts', [])):
        raise core.CoreError('Persistent /data mount is not attached; inspect project storage')
    return cfg


def escape_dollars(value):
    # compose config resolves interpolation; protect literal dollars on its next read.
    if isinstance(value, str):
        return value.replace('$', '$$')
    if isinstance(value, list):
        return [escape_dollars(v) for v in value]
    if isinstance(value, dict):
        return {k: escape_dollars(v) for k, v in value.items()}
    return value


def anonymous_data_volume(info):
    """Allow migration of Docker's anonymous /data volume, never arbitrary binds."""
    mounts = [m for m in info.get('Mounts', []) if m.get('Destination') == '/data']
    if not mounts:
        return None
    if len(mounts) == 1:
        mount = mounts[0]
        name = mount.get('Name', '')
        if (mount.get('Type') == 'volume' and mount.get('Driver') == 'local'
                and mount.get('RW') is True and re.fullmatch(r'[a-f0-9]{64}', name)):
            return name
    raise core.CoreError('/data already has a custom mount; migrate it explicitly')


def mounted_compose(model, volume):
    model = json.loads(json.dumps(model))
    if set(model.get('services', {})) != {'app'}:
        raise core.CoreError('Storage supports the default single-app project only')
    service = model['services']['app']
    mounts = service.setdefault('volumes', [])
    if any(m.get('target') == '/data' and not (
            m.get('source') == 'gyulab_data' or
            (m.get('type') == 'volume' and not m.get('source'))) for m in mounts):
        raise core.CoreError('/data already has a custom mount; migrate it explicitly')
    service['volumes'] = [m for m in mounts if m.get('target') != '/data'] + [
        {'type': 'volume', 'source': 'gyulab_data', 'target': '/data',
         'volume': {'nocopy': True}}]
    service.setdefault('environment', {})['DATA_DIR'] = '/data'
    model.setdefault('volumes', {})['gyulab_data'] = {'external': True, 'name': volume}
    return json.dumps(escape_dollars(model), indent=2).encode() + b'\n'


def validate_tree(root):
    if not stat.S_ISDIR(root.lstat().st_mode) or root.is_symlink():
        raise core.CoreError('Data root must be a real directory')
    total = count = 0
    for base, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(base) / name
            st = path.lstat()
            if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                raise core.CoreError('Data must contain only regular files and directories')
            count += 1
            total += st.st_size if stat.S_ISREG(st.st_mode) else 0
            if count > MAX_FILES or total > MAX_BYTES:
                raise core.CoreError('Storage backup limit is 512 MiB and 20000 entries')
    return total


@contextmanager
def helper(image, volume, readonly=False):
    mount = f'type=volume,src={volume},dst=/data,volume-nocopy' + (',readonly' if readonly else '')
    cid = core.command(['docker', 'create', '--network', 'none', '--mount', mount,
                        '--entrypoint', '/bin/true', image]).stdout.strip()
    if not re.fullmatch(r'[a-f0-9]{12,64}', cid):
        raise core.CoreError('Could not create storage helper')
    try:
        yield cid
    finally:
        core.command(['docker', 'rm', '-f', cid], required=False)


def new_volume(project, image, tree):
    volume = 'gyulab-data-' + identity(project) + '-' + secrets.token_hex(6)
    core.command(['docker', 'volume', 'create', '--label', 'gyulab.storage=' + identity(project), volume])
    with helper(image, volume) as cid:
        core.command(['docker', 'cp', '-a', str(tree), cid + ':/'], timeout=180)
    return volume


def backups(project):
    result = []
    directory = folder(project)
    if not directory.exists():
        return result
    for path in directory.glob('*.json'):
        if not BACKUP_RE.fullmatch(path.stem) or path.is_symlink():
            continue
        try:
            meta = json.loads(path.read_text())
        except FileNotFoundError:
            continue  # A concurrent automatic rotation removed the metadata.
        archive = directory / (path.stem + '.tar.gz')
        if archive.is_file() and not archive.is_symlink():
            result.append({k: meta[k] for k in ('id', 'createdAt', 'bytes', 'reason')})
    return sorted(result, key=lambda r: r['id'], reverse=True)


def status(project):
    cfg = config(project)
    attached = False
    if cfg:
        try:
            _, info = app(project)
            assert_mount(project, info)
            attached = True
        except core.CoreError:
            pass
    pending = (folder(project) / 'pending.json').exists()
    return {'enabled': bool(cfg), 'attached': attached and not pending, 'mountPath': '/data',
            'volume': cfg['volume'] if cfg else None, 'backups': backups(project),
            'message': 'Storage recovery requires operator inspection' if pending else
                       ('Storage attached' if attached else 'Storage is not attached')}


def backup_locked(project, reason='manual'):
    cid, info = app(project)
    cfg = assert_mount(project, info)
    if info['State'].get('Paused'):
        raise core.CoreError('Application is already paused')
    running = info['State']['Running']
    directory = folder(project)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if shutil.disk_usage(directory).free < 2 * MAX_BYTES:
        raise core.CoreError('At least 1 GiB free disk is required for a storage snapshot')
    bid = str(int(time.time())) + '-' + secrets.token_hex(6)
    archive = directory / (bid + '.tar.gz')
    try:
        with tempfile.TemporaryDirectory(prefix='.snapshot-', dir=directory) as tmp:
            tree = Path(tmp) / 'data'
            if running:
                core.command(['docker', 'pause', cid])
            try:
                with helper(info['Image'], cfg['volume'], readonly=True) as reader:
                    core.command(['docker', 'cp', '-a', reader + ':/data', tmp], timeout=180)
            finally:
                if running:
                    core.command(['docker', 'unpause', cid])
            validate_tree(tree)
            # validate_tree rejects symlinks; store hardlinked files independently.
            with tarfile.open(archive, 'w:gz', dereference=True) as tar:
                tar.add(tree, arcname='.', recursive=False)
                for path in sorted(tree.rglob('*')):
                    tar.add(path, arcname=path.relative_to(tree).as_posix(), recursive=False)
        archive.chmod(0o600)
        meta = {'id': bid, 'createdAt': core.iso(), 'bytes': archive.stat().st_size,
                'reason': reason, 'sha256': digest(archive)}
        atomic(directory / (bid + '.json'), json.dumps(meta).encode())
        prune_automatic(project)
        return meta
    except BaseException:
        archive.unlink(missing_ok=True)
        raise


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def prune_automatic(project):
    # Keep manual and recovery snapshots; only bounded rotating classes expire.
    items = backups(project)
    for reason, keep in (('daily', 7), ('before-deploy', 3)):
        for item in [i for i in items if i['reason'] == reason][keep:]:
            for suffix in ('.json', '.tar.gz'):
                (folder(project) / (item['id'] + suffix)).unlink(missing_ok=True)


def verified_archive(project, bid):
    if not isinstance(bid, str) or not BACKUP_RE.fullmatch(bid):
        raise core.CoreError('Invalid storage backup ID', 422)
    directory = folder(project)
    archive, meta = directory / (bid + '.tar.gz'), directory / (bid + '.json')
    if any(p.is_symlink() or not p.is_file() for p in (archive, meta)):
        raise core.CoreError('Storage backup not found', 404)
    if digest(archive) != json.loads(meta.read_text())['sha256']:
        raise core.CoreError('Storage backup checksum mismatch')
    return archive


def delete_backup(project, bid):
    archive = verified_archive(project, bid)
    metadata = archive.with_suffix('').with_suffix('.json')
    record = json.loads(metadata.read_text())
    if record.get('id') != bid or record.get('reason') not in ('manual', 'before-restore'):
        raise core.CoreError('Only manual and before-restore backups can be deleted', 409)
    archive.unlink()
    metadata.unlink()


def extract_archive(archive, tree):
    total = count = 0
    seen = set()
    directories = []
    with tarfile.open(archive, 'r:gz') as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            if (path.is_absolute() or '..' in path.parts or (not path.parts and not member.isdir()) or
                    '\\' in member.name or ':' in member.name or str(path) in seen or
                    not (member.isfile() or member.isdir())):
                raise core.CoreError('Unsafe storage archive member')
            seen.add(str(path))
            count += 1 if path.parts else 0
            total += member.size
            if count > MAX_FILES or total > MAX_BYTES:
                raise core.CoreError('Storage archive exceeds limits')
            dest = tree.joinpath(*path.parts)
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                directories.append((dest, member))
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, dest.open('xb') as out:
                    shutil.copyfileobj(source, out)
                os.chmod(dest, member.mode & 0o777)
                os.chown(dest, member.uid, member.gid)
    for dest, member in reversed(directories):
        os.chmod(dest, member.mode & 0o777)
        os.chown(dest, member.uid, member.gid)


def switch(project, tree, info):
    path, args = compose(project)
    original = path.read_bytes()
    original_cfg = config(project)
    model = json.loads(core.command([*args, 'config', '--format', 'json']).stdout)
    # On first activation preserve the stopped container's writable layer too.
    # Recreating the original image alone would discard its unmounted /data.
    recovery_compose = original
    if not original_cfg:
        recovery_image = core.command(['docker', 'commit', app(project)[0]], timeout=180).stdout.strip()
        if not re.fullmatch(r'sha256:[a-f0-9]{64}', recovery_image):
            raise core.CoreError('Could not preserve the original container')
        recovery_model = json.loads(json.dumps(model))
        recovery_model['services']['app']['image'] = recovery_image
        original_volume = anonymous_data_volume(info)
        # docker commit excludes mounted data. Reconnect the exact old anonymous
        # volume during recovery rather than letting the image create an empty one.
        recovery_compose = (mounted_compose(recovery_model, original_volume) if original_volume
                            else json.dumps(escape_dollars(recovery_model)).encode())
    volume = new_volume(project, info['Image'], tree)
    updated = mounted_compose(model, volume)
    cfg_path = folder(project) / 'config.json'
    # Journal both configurations before changing the service. An interrupted worker
    # must be inspected, never silently replayed or reseeded.
    journal = folder(project) / 'pending.json'
    if journal.exists():
        raise core.CoreError('Storage recovery requires operator inspection')
    atomic(journal, json.dumps({'previous': recovery_compose.decode(), 'previousConfig': original_cfg,
                               'newVolume': volume}).encode())
    try:
        atomic(path, updated)
        core.command([*args, 'config', '--quiet'])
        core.command([*args, 'up', '-d', '--no-build', '--force-recreate', 'app'], timeout=180)
        if not project_rollback.health(project):
            raise core.CoreError('Storage switch failed application health verification')
        atomic(cfg_path, json.dumps({'volume': volume}).encode())
        assert_mount(project, app(project)[1])
    except BaseException:
        atomic(path, recovery_compose)
        if original_cfg:
            atomic(cfg_path, json.dumps(original_cfg).encode())
        else:
            cfg_path.unlink(missing_ok=True)
        core.command([*args, 'up', '-d', '--no-build', '--force-recreate', 'app'], timeout=180)
        if not project_rollback.health(project):
            raise core.CoreError('Storage recovery incomplete; inspect pending.json before retrying')
        journal.unlink()
        raise
    journal.unlink()


def validate(operation, params):
    allowed = {'id', 'confirmName'} | ({'backupId'} if operation in ('storage.restore', 'storage.delete_backup') else set())
    if set(params) - allowed or operation not in {'storage.enable', 'storage.backup', 'storage.restore', 'storage.delete_backup'}:
        raise core.CoreError('Invalid storage operation', 422)
    project = core.project_row(params.get('id'))
    if operation != 'storage.backup' and params.get('confirmName') != project['name']:
        raise core.CoreError('Confirm the project name', 422)
    if operation in ('storage.restore', 'storage.delete_backup'):
        verified_archive(project, params.get('backupId'))
    return project


def execute(operation, params):
    with locked():
        project = validate(operation, params)
        directory = folder(project)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (directory / 'pending.json').exists():
            raise core.CoreError('Storage recovery requires operator inspection')
        cid, info = app(project)
        _, args = compose(project)
        if operation == 'storage.delete_backup':
            delete_backup(project, params['backupId'])
        elif operation == 'storage.backup':
            backup_locked(project)
        elif operation == 'storage.enable' and config(project):
            assert_mount(project, info)
        else:
            if not info['State']['Running'] or info['State'].get('Paused'):
                raise core.CoreError('Start the application before changing storage')
            if operation == 'storage.restore':
                assert_mount(project, info)
                archive = verified_archive(project, params['backupId'])
                backup_locked(project, 'before-restore')
            else:
                anonymous_data_volume(info)
                probe = core.command(['docker', 'exec', cid, '/bin/sh', '-c', 'test -d /data'], required=False)
                if probe.returncode not in (0, 1):
                    raise core.CoreError('Cannot inspect existing /data; activation refused')
                uid = core.command(['docker', 'exec', cid, 'id', '-u']).stdout.strip()
                gid = core.command(['docker', 'exec', cid, 'id', '-g']).stdout.strip()
                if not uid.isdigit() or not gid.isdigit():
                    raise core.CoreError('Cannot determine application storage ownership')
            core.command([*args, 'stop', 'app'], timeout=90)
            try:
                with tempfile.TemporaryDirectory(prefix='.restore-', dir=directory) as tmp:
                    tree = Path(tmp) / 'data'
                    tree.mkdir()
                    if operation == 'storage.restore':
                        extract_archive(archive, tree)
                    elif probe.returncode == 0:
                        tree.rmdir()
                        core.command(['docker', 'cp', '-a', cid + ':/data', tmp], timeout=180)
                    else:
                        tree.chmod(0o755)
                        os.chown(tree, int(uid), int(gid))
                    validate_tree(tree)
                    switch(project, tree, info)
            except BaseException:
                # switch may already have recreated the original service.
                core.command([*args, 'start', 'app'], required=False)
                raise
            if operation == 'storage.enable':
                backup_locked(project, 'activation')
        core.clear_cache()
        return {**status(project), 'message': 'Persistent storage operation completed'}


def before_deploy(project):
    if (folder(project) / 'pending.json').exists():
        raise core.CoreError('Resolve pending storage recovery before deploying')
    if config(project):
        backup_locked(project, 'before-deploy')


def stream_download(project, bid, output):
    # Open the verified file under the same lock as snapshot rotation. Linux keeps
    # an open archive readable even if rotation unlinks it during the download.
    with locked():
        archive = verified_archive(project, bid)
        source = archive.open('rb')
    with source:
        output.write(json.dumps({'data': {'filename': 'storage-' + bid + '.tar.gz'}}).encode() + b'\n')
        shutil.copyfileobj(source, output)
    output.flush()


def daily():
    failures = []
    for project in core.registry('SELECT * FROM projects'):
        try:
            if project['name'] in core.PROTECTED or not config(project):
                continue
            with locked():
                current = core.project_row(project['id'])
                if identity(current) != identity(project):
                    raise core.CoreError('Project identity changed during backup scheduling')
                project = current
                if (folder(project) / 'pending.json').exists():
                    raise core.CoreError('Pending storage recovery')
                backup_locked(project, 'daily')
        except Exception:
            failures.append(project['name'])
    if failures:
        raise core.CoreError('Daily storage backup failed: ' + ', '.join(failures))


if __name__ == '__main__':
    daily()
