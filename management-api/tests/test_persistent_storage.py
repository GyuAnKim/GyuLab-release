"""Storage safety tests; Docker interactions are simulated, not live execution."""
import io
import json
import os
import sys
import tarfile
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.modules.setdefault('fcntl', types.ModuleType('fcntl'))
from app import core, persistent_storage as storage, project_rollback

PROJECT = {'id': 7, 'name': 'me', 'created_at': '2026-12-27', 'path': '/srv/projects/me', 'port': 8101}
IMAGE = 'sha256:' + 'a' * 64
CID = 'b' * 64


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patch = patch.object(storage, 'ROOT', self.root)
        self.patch.start()
        storage.folder(PROJECT).mkdir()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_identity_changes_on_project_recreation(self):
        self.assertNotEqual(storage.identity(PROJECT), storage.identity({**PROJECT, 'created_at': 'later'}))

    def test_identity_rejects_invalid_name(self):
        with self.assertRaises(core.CoreError):
            storage.identity({**PROJECT, 'name': '../other'})

    def test_compose_preserves_other_settings_and_uses_external_volume(self):
        model = {'services': {'app': {'image': 'app', 'ports': ['127.0.0.1:8101:8000'],
                                     'environment': {'PASSWORD': 'a$b${LITERAL}'}}}}
        output = json.loads(storage.mounted_compose(model, 'test-volume'))
        self.assertEqual(output['services']['app']['ports'], model['services']['app']['ports'])
        self.assertEqual(output['services']['app']['environment']['PASSWORD'], 'a$$b$${LITERAL}')
        self.assertEqual(output['services']['app']['environment']['DATA_DIR'], '/data')
        self.assertEqual(output['volumes']['gyulab_data'], {'external': True, 'name': 'test-volume'})
        self.assertTrue(output['services']['app']['volumes'][0]['volume']['nocopy'])
        self.assertNotIn('volumes', model['services']['app'])

    def test_rejects_custom_mount_and_multi_service(self):
        for model in ({'services': {'app': {'volumes': [{'source': '/host', 'target': '/data'}]}}},
                      {'services': {'app': {}, 'db': {}}}):
            with self.assertRaises(core.CoreError):
                storage.mounted_compose(model, 'new')

    def test_anonymous_image_volume_is_migratable(self):
        name = '5a18f7370aed92b0e067acd0de1ae47bb12c53212b9ce100dafd0a4b7dc98a0f'
        mount = {'Type': 'volume', 'Name': name, 'Destination': '/data', 'Driver': 'local', 'RW': True}
        self.assertEqual(storage.anonymous_data_volume({'Mounts': [mount]}), name)
        self.assertIsNone(storage.anonymous_data_volume({'Mounts': []}))
        for changes in ({'Type': 'bind'}, {'RW': False}, {'Name': 'other-project'}, {'Driver': 'nfs'}):
            with self.assertRaises(core.CoreError):
                storage.anonymous_data_volume({'Mounts': [{**mount, **changes}]})
        output = json.loads(storage.mounted_compose({'services': {'app': {
            'volumes': [{'type': 'volume', 'target': '/data'}]}}}, 'new-volume'))
        self.assertEqual(output['volumes']['gyulab_data']['name'], 'new-volume')

    def archive(self, members):
        path = self.root / 'input.tar.gz'
        with tarfile.open(path, 'w:gz') as tar:
            for name, kind, data in members:
                entry = tarfile.TarInfo(name)
                entry.type = kind
                entry.size = len(data) if kind == tarfile.REGTYPE else 0
                entry.mode = 0o755 if kind == tarfile.DIRTYPE else 0o644
                if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    entry.linkname = '/etc/passwd'
                tar.addfile(entry, io.BytesIO(data) if entry.isfile() else None)
        return path

    def test_archive_roundtrip_content_upload_and_resume(self):
        archive = self.archive([('.', tarfile.DIRTYPE, b''), ('content', tarfile.DIRTYPE, b''),
                                ('content/site.json', tarfile.REGTYPE, b'{"name":"saved"}'),
                                ('uploads/pic/a.png', tarfile.REGTYPE, b'picture'),
                                ('uploads/resume.pdf', tarfile.REGTYPE, b'pdf')])
        dest = self.root / 'restored'
        dest.mkdir()
        with patch.object(storage.os, 'chown', create=True):
            storage.extract_archive(archive, dest)
        self.assertEqual((dest / 'content/site.json').read_text(), '{"name":"saved"}')
        self.assertEqual((dest / 'uploads/pic/a.png').read_bytes(), b'picture')
        self.assertEqual((dest / 'uploads/resume.pdf').read_bytes(), b'pdf')

    def test_archive_rejects_escape_links_special_files_duplicates(self):
        for name, kind in [('../outside', tarfile.REGTYPE), ('/etc/passwd', tarfile.REGTYPE),
                           ('C:/escape', tarfile.REGTYPE), ('a\\b', tarfile.REGTYPE),
                           ('link', tarfile.SYMTYPE), ('hard', tarfile.LNKTYPE),
                           ('fifo', tarfile.FIFOTYPE)]:
            with self.subTest(name=name):
                path = self.archive([(name, kind, b'bad')])
                with self.assertRaises(core.CoreError):
                    storage.extract_archive(path, self.root / 'out')
        path = self.archive([('same', tarfile.REGTYPE, b'a'), ('same', tarfile.REGTYPE, b'b')])
        with patch.object(storage.os, 'chown', create=True), self.assertRaises(core.CoreError):
            storage.extract_archive(path, self.root / 'duplicates')

    def test_archive_enforces_expanded_size_limit(self):
        path = self.archive([('large', tarfile.REGTYPE, b'12345')])
        with patch.object(storage, 'MAX_BYTES', 4), self.assertRaises(core.CoreError):
            storage.extract_archive(path, self.root / 'out')

    def test_backup_id_and_checksum_are_enforced(self):
        bid = '1798331946-123456abcdef'
        directory = storage.folder(PROJECT)
        data = directory / (bid + '.tar.gz')
        data.write_bytes(b'archive')
        (directory / (bid + '.json')).write_text(json.dumps({'sha256': storage.digest(data)}))
        self.assertEqual(storage.verified_archive(PROJECT, bid), data)
        data.write_bytes(b'changed')
        for value in (bid, '../other', None):
            with self.assertRaises(core.CoreError):
                storage.verified_archive(PROJECT, value)

    def test_delete_only_manual_and_before_restore_backups(self):
        directory = storage.folder(PROJECT)
        for index, reason in enumerate(('manual', 'before-restore', 'activation', 'daily')):
            bid = str(1798331946 + index) + '-123456abcdef'
            archive = directory / (bid + '.tar.gz')
            archive.write_bytes(b'archive')
            metadata = directory / (bid + '.json')
            metadata.write_text(json.dumps({'id': bid, 'reason': reason, 'sha256': storage.digest(archive)}))
            if reason in ('manual', 'before-restore'):
                storage.delete_backup(PROJECT, bid)
                self.assertFalse(archive.exists())
                self.assertFalse(metadata.exists())
            else:
                with self.assertRaises(core.CoreError):
                    storage.delete_backup(PROJECT, bid)
                self.assertTrue(archive.exists())
                self.assertTrue(metadata.exists())

    def test_volume_cannot_cross_project_identity(self):
        (storage.folder(PROJECT) / 'config.json').write_text('{"volume":"gyulab-data-other"}')
        with self.assertRaises(core.CoreError):
            storage.config(PROJECT)

    def test_retention_keeps_manual_and_safety_backups(self):
        directory = storage.folder(PROJECT)
        for i, reason in enumerate(['daily'] * 9 + ['before-deploy'] * 5 + ['manual', 'before-restore']):
            bid = str(1798331940 + i) + '-123456abcdef'
            (directory / (bid + '.json')).write_text(json.dumps({'id': bid, 'reason': reason, 'bytes': 1, 'createdAt': 'now'}))
            (directory / (bid + '.tar.gz')).write_bytes(b'a')
        storage.prune_automatic(PROJECT)
        reasons = [i['reason'] for i in storage.backups(PROJECT)]
        self.assertEqual(reasons.count('daily'), 7)
        self.assertEqual(reasons.count('before-deploy'), 3)
        self.assertIn('manual', reasons)
        self.assertIn('before-restore', reasons)

    def test_pending_recovery_blocks_deploy(self):
        (storage.folder(PROJECT) / 'pending.json').write_text('{}')
        with self.assertRaises(core.CoreError):
            storage.before_deploy(PROJECT)

    def test_deploy_snapshots_existing_volume_without_reseeding(self):
        with patch.object(storage, 'config', return_value={'volume': 'existing'}), \
             patch.object(storage, 'backup_locked') as backup:
            storage.before_deploy(PROJECT)
            backup.assert_called_once_with(PROJECT, 'before-deploy')

    def test_readonly_wrong_or_missing_volume_is_not_attached(self):
        cfg = {'volume': 'expected'}
        with patch.object(storage, 'config', return_value=cfg):
            for mounts in ([], [{'Type': 'volume', 'Name': 'wrong', 'Destination': '/data', 'RW': True}],
                           [{'Type': 'volume', 'Name': 'expected', 'Destination': '/data', 'RW': False}]):
                with self.assertRaises(core.CoreError):
                    storage.assert_mount(PROJECT, {'Mounts': mounts})
            self.assertEqual(storage.assert_mount(PROJECT, {'Mounts': [
                {'Type': 'volume', 'Name': 'expected', 'Destination': '/data', 'RW': True}]}), cfg)

    def test_switch_failure_restores_original_volume_and_compose(self):
        directory = storage.folder(PROJECT)
        compose_path = self.root / 'compose.yaml'
        compose_path.write_text('original')
        cfg = {'volume': 'old'}
        def command(args, **kwargs):
            return types.SimpleNamespace(stdout=json.dumps({'services': {'app': {}}}) if args[-3:] == ['config', '--format', 'json'] else '', returncode=0)
        with patch.object(storage, 'compose', return_value=(compose_path, ['docker', 'compose'])), \
             patch.object(storage, 'config', return_value=cfg), \
             patch.object(storage, 'new_volume', return_value='new'), \
             patch.object(core, 'command', side_effect=command), \
             patch.object(project_rollback, 'health', side_effect=[False, True]):
            with self.assertRaises(core.CoreError):
                storage.switch(PROJECT, self.root, {'Image': IMAGE})
        self.assertEqual(compose_path.read_text(), 'original')
        self.assertEqual(json.loads((directory / 'config.json').read_text()), cfg)
        self.assertFalse((directory / 'pending.json').exists())

    def test_data_files_are_outside_source_sync_and_rollback(self):
        self.assertNotIn(storage.ROOT, [Path(PROJECT['path']), Path(PROJECT['path']).parent])
        self.assertIn('compose.yaml', project_rollback.PROTECTED_PROJECT_FILES)

    def test_failed_snapshot_always_unpauses_running_app(self):
        calls = []
        def command(args, **kwargs):
            calls.append(args)
            if args[:2] == ['docker', 'cp']:
                raise core.CoreError('Copy failed')
            return types.SimpleNamespace(stdout='', returncode=0)
        with patch.object(storage, 'app', return_value=(CID, {'Image': IMAGE, 'State': {'Running': True}})), \
             patch.object(storage, 'assert_mount', return_value={'volume': 'old'}), \
             patch.object(storage, 'helper', return_value=nullcontext('reader')), \
             patch.object(core, 'command', side_effect=command):
            with self.assertRaises(core.CoreError):
                storage.backup_locked(PROJECT)
        self.assertIn(['docker', 'pause', CID], calls)
        self.assertIn(['docker', 'unpause', CID], calls)
        self.assertEqual(storage.backups(PROJECT), [])

    def test_restore_backs_up_first_and_builds_a_clean_tree(self):
        archive = self.archive([('content/keep.json', tarfile.REGTYPE, b'saved')])
        events = []
        def command(args, **kwargs):
            events.append(args[-2:])
            return types.SimpleNamespace(stdout='', returncode=0)
        def switch(project, tree, info):
            self.assertEqual((tree / 'content/keep.json').read_bytes(), b'saved')
            self.assertFalse((tree / 'deleted.json').exists())
            events.append('switch')
        with patch.object(storage, 'locked', return_value=nullcontext()), \
             patch.object(storage, 'validate', return_value=PROJECT), \
             patch.object(storage, 'app', return_value=(CID, {'Image': IMAGE, 'State': {'Running': True}})), \
             patch.object(storage, 'compose', return_value=(self.root / 'compose', ['docker', 'compose'])), \
             patch.object(storage, 'assert_mount', return_value={'volume': 'old'}), \
             patch.object(storage, 'verified_archive', return_value=archive), \
             patch.object(storage, 'backup_locked', side_effect=lambda *args: events.append('backup')), \
             patch.object(storage, 'switch', side_effect=switch), \
             patch.object(storage, 'status', return_value={}), \
             patch.object(storage.os, 'chown', create=True), \
             patch.object(core, 'command', side_effect=command):
            storage.execute('storage.restore', {'id': '7', 'confirmName': 'me', 'backupId': 'test'})
        self.assertLess(events.index('backup'), events.index(['stop', 'app']))
        self.assertLess(events.index(['stop', 'app']), events.index('switch'))

    def test_initial_activation_failure_recovers_writable_layer_image(self):
        path = self.root / 'compose.yaml'
        path.write_text('original')
        def command(args, **kwargs):
            if args[:2] == ['docker', 'commit']:
                return types.SimpleNamespace(stdout=IMAGE, returncode=0)
            return types.SimpleNamespace(stdout=json.dumps({'services': {'app': {'image': 'original'}}}), returncode=0)
        with patch.object(storage, 'compose', return_value=(path, ['docker', 'compose'])), \
             patch.object(storage, 'config', return_value=None), \
             patch.object(storage, 'app', return_value=(CID, {})), \
             patch.object(storage, 'new_volume', return_value='new'), \
             patch.object(core, 'command', side_effect=command), \
             patch.object(project_rollback, 'health', side_effect=[False, True]):
            with self.assertRaises(core.CoreError):
                storage.switch(PROJECT, self.root, {'Image': IMAGE})
        self.assertEqual(json.loads(path.read_text())['services']['app']['image'], IMAGE)
        self.assertFalse((storage.folder(PROJECT) / 'config.json').exists())
        self.assertFalse((storage.folder(PROJECT) / 'pending.json').exists())

    def test_initial_activation_failure_reconnects_exact_anonymous_volume(self):
        path = self.root / 'compose.yaml'
        path.write_text('original')
        volume = '5a18f7370aed92b0e067acd0de1ae47bb12c53212b9ce100dafd0a4b7dc98a0f'
        info = {'Image': IMAGE, 'Mounts': [{'Type': 'volume', 'Name': volume,
                'Driver': 'local', 'Destination': '/data', 'RW': True}]}
        def command(args, **kwargs):
            if args[:2] == ['docker', 'commit']:
                return types.SimpleNamespace(stdout=IMAGE, returncode=0)
            return types.SimpleNamespace(stdout=json.dumps({'services': {'app': {'image': 'original'}}}), returncode=0)
        with patch.object(storage, 'compose', return_value=(path, ['docker', 'compose'])), \
             patch.object(storage, 'config', return_value=None), \
             patch.object(storage, 'app', return_value=(CID, info)), \
             patch.object(storage, 'new_volume', return_value='new'), \
             patch.object(core, 'command', side_effect=command), \
             patch.object(project_rollback, 'health', side_effect=[False, True]):
            with self.assertRaises(core.CoreError):
                storage.switch(PROJECT, self.root, info)
        model = json.loads(path.read_text())
        self.assertEqual(model['volumes']['gyulab_data'], {'external': True, 'name': volume})
        self.assertEqual(model['services']['app']['image'], IMAGE)
        self.assertFalse((storage.folder(PROJECT) / 'config.json').exists())


if __name__ == '__main__':
    unittest.main()
