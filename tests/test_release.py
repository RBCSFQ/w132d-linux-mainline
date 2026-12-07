# SPDX-License-Identifier: MIT
"""Exercise release selection, immutable publication and package boundaries."""
import copy
import difflib
import importlib.util
import json
from datetime import datetime, timezone
from email.message import Message
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from w132dlib import build, cli, inputs, packages, repository, release, verification
from w132dlib.common import ROOT, PACKAGES, digest_tree, output, read_json, run, sha256, write_json


def load_build_workflow():
    import yaml  # pyright: ignore[reportMissingImports, reportMissingModuleSource]

    return yaml.load((ROOT / '.github/workflows/build.yml').read_text(), Loader=yaml.BaseLoader)


def make_deb(directory, name, version, filename='opaque.deb', payload=None):
    directory = Path(directory)
    with tempfile.TemporaryDirectory() as temporary:
        tree = Path(temporary)
        (tree / 'DEBIAN').mkdir()
        (tree / 'DEBIAN/control').write_text(
            f'Package: {name}\nVersion: {version}\nArchitecture: arm64\n'
            'Maintainer: Test <test@example.invalid>\nDescription: Test fixture\n')
        if payload:
            for relative, text in payload.items():
                target = tree / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
            conffiles = [r for r in payload if r.startswith('etc/')]
            if conffiles:
                (tree / 'DEBIAN/conffiles').write_text('\n'.join('/' + r for r in conffiles) + '\n')
        dest = directory / filename
        run(['dpkg-deb', '--root-owner-group', '--build', tree, dest], stdout=subprocess.DEVNULL)
        return dest


def lock(version='20261015.100.1', channel='stable'):
    return {'schema': 1, 'version': version, 'channel': channel, 'project_commit': 'a' * 40,
            'linux': {'tag': 'v7.2.10'}, 'armbian': {'tag': 'v26.5.1'},
            'uboot': {'tag': 'v2026.10'}, 'repository': 'https://example.invalid'}


class Inputs(unittest.TestCase):
    def test_stable_update_detection_ignores_tests_and_markdown_changes(self):
        released = lock()
        released['inputs'] = {'flash/README.md': 'original', 'flash/flash.py': 'original',
                              'tests/test_release.py': 'original'}
        state = repository.next_state({}, released, [])

        current = copy.deepcopy(released)
        current['project_commit'] = 'b' * 40
        current['inputs']['flash/README.md'] = 'edited'
        self.assertFalse(inputs.changed(current, state))

        current['inputs']['tests/test_release.py'] = 'edited'
        self.assertFalse(inputs.changed(current, state))

        current['inputs']['flash/flash.py'] = 'edited'
        self.assertTrue(inputs.changed(current, state))

    def test_follow_debian_stable_waits_for_supported_armbian_release(self):
        commit = 'b' * 40
        image = {'distro': 'forky', 'board_support': 'conf', 'armbian_version': '27.8.3',
                 'variant': 'minimal', 'file_url': 'https://dl.armbian.com/board/Armbian_27.8.3.img.xz'}
        nightly = dict(image, armbian_version='27.11.0-trunk.1')
        urls = {
            'https://github.armbian.com/armbian-images.json': {'assets': [image, nightly]},
            inputs.ARMBIAN_API + '/git/matching-refs/heads/v': [
                {'ref': 'refs/heads/v27.08', 'object': {'sha': commit}}],
            f'{inputs.ARMBIAN_API}/contents/config/distributions/forky/support?ref={commit}': {'content': 'Y3NjCg=='},
        }
        with tempfile.TemporaryDirectory() as temp, patch.object(inputs, 'debian_stable', return_value='forky'), \
                patch.object(inputs, 'api', side_effect=urls.__getitem__):
            path = Path(temp) / 'lock.json'
            current = inputs.create_lock(path, channel='stable', follow_debian=True)
            self.assertEqual(current['build']['release'], 'trixie')
            state = repository.next_state({}, dict(current, preview=False), [])
            self.assertFalse(inputs.changed(current, state))

            urls[f'{inputs.ARMBIAN_API}/contents/config/distributions/forky/support?ref={commit}']['content'] = 'c3VwcG9ydGVkCg=='
            newer = inputs.create_lock(path, channel='stable', follow_debian=True)
            self.assertEqual(newer['build']['release'], 'forky')
            self.assertEqual(newer['primary_debian'], 'trixie')
            self.assertEqual(newer['armbian']['branch'], 'v27.08')
            self.assertEqual(newer['armbian']['version'], '27.8.3')
            self.assertEqual(newer['armbian']['commit'], commit)
            self.assertTrue(inputs.changed(newer, state))
            inputs.validate_lock(newer)
            with self.assertRaisesRegex(ValueError, 'restricted to validation'):
                repository.next_state(state, newer, [])

    def test_build_uses_locked_debian_and_stages_its_apt_suites(self):
        with tempfile.TemporaryDirectory() as temp:
            framework = Path(temp) / 'framework'
            framework.mkdir()
            framework_source = {'branch': 'v27.08', 'version': '27.8.3', 'commit': 'b' * 40}
            with patch.object(inputs, 'armbian_for_debian', return_value=framework_source):
                candidate = inputs.create_lock(Path(temp) / 'lock.json', debian='forky')
            staging = build.stage(candidate, framework, {})
            with patch.object(build, 'ROOT', Path(temp)), patch.object(build, 'fetch', return_value={}), \
                    patch.object(build, 'stage', return_value=staging), \
                    patch.object(build, 'checkout', return_value=framework), \
                    patch.object(build, 'run') as compile_command, patch.object(packages, 'collect'):
                build.build(candidate, framework=framework)
            self.assertIn('RELEASE=forky', compile_command.call_args.args[0])
            apt = framework / 'userpatches/overlay/bsp-cli/etc/apt'
            self.assertIn('Suites: forky-stable', (apt / 'sources.list.d/w132d.sources').read_text())
            self.assertIn('Suites: forky-experimental', (apt / 'sources.list.d/w132d-experimental.sources').read_text())
            self.assertIn('a=forky-experimental', (apt / 'preferences.d/w132d-kernel').read_text())

    def test_first_upstream_major_builds_once_as_a_candidate_before_publication(self):
        candidate = lock()
        candidate.update(build={'release': 'forky'}, primary_debian='trixie', preview=True)
        with tempfile.TemporaryDirectory() as temp, patch.object(inputs, 'create_lock', return_value=candidate), \
                patch.object(repository, 'remote_state') as remote_state, \
                patch.dict(os.environ, GITHUB_REPOSITORY='owner/repo', GITHUB_REPOSITORY_ID='12'), \
                patch.object(cli, 'api') as api:
            path = Path(temp) / 'outputs'
            args = ['fetch', '--follow-debian-stable', '--channel', 'stable', '--detect', '--outputs', str(path)]
            api.return_value = {'artifacts': []}
            cli.main(args)
            first = dict(line.split('=', 1) for line in path.read_text().splitlines())
            self.assertEqual((first['changed'], first['publishable']), ('true', 'false'))
            self.assertTrue(first['candidate'].startswith('verified-candidate-forky-'))
            self.assertIn('name=' + first['candidate'], api.call_args.args[0])

            run = {'head_branch': 'main', 'head_sha': candidate['project_commit'], 'head_repository_id': 34}
            api.return_value = {'artifacts': [{'name': first['candidate'], 'expired': False, 'workflow_run': run}]}
            cli.main(args)
            untrusted = dict(line.split('=', 1) for line in path.read_text().splitlines())
            self.assertEqual(untrusted['changed'], 'true')

            run['head_repository_id'] = 12
            cli.main(args)
            second = dict(line.split('=', 1) for line in path.read_text().splitlines())
            self.assertEqual(second['candidate'], first['candidate'])
            self.assertEqual((second['changed'], second['publishable']), ('false', 'false'))
            remote_state.assert_not_called()

    def test_repeat_build_accepts_only_the_framework_customization_template(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            template = root / 'config/templates/customize-image.sh.template'
            template.parent.mkdir(parents=True)
            template.write_text('#!/bin/bash\ntrue\n')
            candidate = read_json(ROOT / 'config/sources.json')
            candidate.update(version='20261015.100.1', source_date_epoch=1000, inputs={'test': 'digest'})
            build.stage(candidate, root, {})
            customize = root / 'userpatches/customize-image.sh'
            shutil.copy2(template, customize)
            build.stage(candidate, root, {})
            customize.write_text('#!/bin/bash\necho private\n')
            with self.assertRaisesRegex(ValueError, 'private customize-image.sh'):
                build.stage(candidate, root, {})
            self.assertIn('private', customize.read_text())

    def test_new_kernel_series_and_combined_updates(self):
        def api(url):
            if 'kernel.org' in url:
                return {'releases': [{'moniker': 'stable', 'version': '7.3'}, {'moniker': 'stable', 'version': '7.2.12'},
                                     {'moniker': 'mainline', 'version': '7.4-rc1'}]}
            return [{'name': name} for name in ('v2026.07', 'v2026.10', 'v2027.01-rc1', 'c2027.01')]
        with patch.object(inputs, 'api', side_effect=api), patch.object(inputs, 'resolve_tag', return_value='b' * 40):
            result = inputs.kernel_and_uboot()
        self.assertEqual(result['linux']['tag'], 'v7.3')
        self.assertEqual(result['uboot']['tag'], 'v2026.10')

    def test_no_change_skips_but_detection_errors_fail(self):
        current = lock()
        current.update(inputs={'driver.c': 'source-hash'}, blobs={'loader': {'sha256': 'blob-hash'}})
        state = repository.next_state({}, current, [])
        with patch.object(repository, 'remote_state', return_value=state):
            self.assertFalse(inputs.changed(current))
            newer = copy.deepcopy(current)
            newer['linux']['tag'] = 'v7.3'
            self.assertTrue(inputs.changed(newer))
            for name in ('inputs', 'blobs'):
                with self.subTest(changed=name):
                    newer = copy.deepcopy(current)
                    newer[name]['new-input'] = 'changed'
                    self.assertTrue(inputs.changed(newer))
            newer = copy.deepcopy(current)
            newer.update(version='20261016.101.1', project_commit='b' * 40)
            self.assertFalse(inputs.changed(newer))
        with HTTPError('https://example.invalid', 503, 'Unavailable', Message(), None) as error, \
                patch.object(repository, 'api', side_effect=error):
            with self.assertRaises(HTTPError):
                repository.remote_state('https://example.invalid')

    def test_missing_history_or_digest_requires_publication(self):
        current = lock()
        current['inputs'] = {'driver.c': 'source-hash'}
        for state in ({'channels': {}}, {'channels': {'stable': [current]}}):
            with self.subTest(state=state), patch.object(repository, 'remote_state', return_value=state):
                self.assertTrue(inputs.changed(current))

    @unittest.skipUnless(shutil.which('dpkg'), 'dpkg version comparison is required')
    def test_shanghai_version_and_experimental_order(self):
        stamp = datetime(2026, 10, 14, 18, tzinfo=timezone.utc)
        stable = inputs.release_version('stable', stamp, 123, 2)
        experimental = inputs.release_version('experimental', stamp, 123, 2)
        self.assertEqual(stable, '20261015.123.2')
        self.assertTrue(repository.version_newer(stable, experimental))

    def test_cache_digest_tracks_contents_paths_and_modes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / 'driver.c'
            path.write_text('original')
            before = digest_tree(root)
            path.write_text('changed')
            self.assertNotEqual(before, digest_tree(root))
            before = digest_tree(root)
            path.chmod(0o755)
            self.assertNotEqual(before, digest_tree(root))
            before = digest_tree(root)
            path.rename(root / 'board.c')
            self.assertNotEqual(before, digest_tree(root))
        self.assertIn('userpatches/extensions/w132d', inputs.INPUT_DIRS)
        self.assertIn('userpatches/overlay', inputs.INPUT_DIRS)

    def test_patch_conflict_is_fatal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run(['git', 'init', '-q', root])
            (root / 'file').write_text('before\n')
            patchfile = root / 'change.patch'
            patchfile.write_text('diff --git a/file b/file\n--- a/file\n+++ b/file\n@@ -1 +1 @@\n-before\n+after\n')
            verification.strict_apply(root, [patchfile])
            self.assertEqual((root / 'file').read_text(), 'after\n')
            with self.assertRaises(subprocess.CalledProcessError):
                verification.strict_apply(root, [patchfile])

    @unittest.skipUnless(shutil.which('patch'), 'GNU patch is required')
    def test_patch_gate_checks_armbian_context_matching(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run(['git', 'init', '-q', root])
            source = root / 'file'
            original = 'before\ncontext1\ncontext2\ncontext3\ncontext4\nold\nsuffix\nafter\nlast\n'
            source.write_text(original)
            patchfile = root / 'change.patch'
            # Git accepts asymmetric context in the middle of a file; GNU
            # patch interprets the shorter suffix as an end-of-file anchor.
            patchfile.write_text('--- a/file\n+++ b/file\n@@ -2,6 +2,6 @@\n'
                                 ' context1\n context2\n context3\n context4\n-old\n+new\n suffix\n')
            run(['git', 'apply', '--check', patchfile], cwd=root)
            with self.assertRaisesRegex(ValueError, 'GNU patch rejected change.patch'):
                verification.strict_apply(root, [patchfile])
            self.assertEqual(source.read_text(), original)
            self.assertFalse(list(root.glob('*.rej')) + list(root.glob('*.orig')))

            expected = original.replace('old\n', 'new\n')
            patchfile.write_text(''.join(difflib.unified_diff(original.splitlines(keepends=True),
                                                            expected.splitlines(keepends=True),
                                                            fromfile='a/file', tofile='b/file')))
            verification.strict_apply(root, [patchfile])
            self.assertEqual(source.read_text(), expected)


@unittest.skipUnless(shutil.which('dpkg-deb'), 'Debian package tools are required')
class Packages(unittest.TestCase):
    def test_metadata_selection_ignores_names_and_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            p = make_deb(root, PACKAGES[0], '20261015.1.1', 'unexpected-name.deb')
            make_deb(root, PACKAGES[0], '20261014.1.1', 'newest-looking.deb')
            selected = packages.select(root, '20261015.1.1', [PACKAGES[0]])
            self.assertEqual(selected[PACKAGES[0]], p)
            make_deb(root, PACKAGES[0], '20261015.1.1', 'conflict.deb', {'usr/share/changed': 'changed'})
            with self.assertRaisesRegex(ValueError, 'Conflicting packages'):
                packages.select(root, '20261015.1.1', [PACKAGES[0]])

    def test_dependencies_and_repacking_are_deterministic(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = make_deb(root, PACKAGES[0], '20261015.1.1')
            second = root / 'second.deb'
            shutil.copy2(first, second)
            packages.finalize(first, 1000)
            packages.finalize(second, 1000)
            self.assertEqual(sha256(first), sha256(second))
            before = sha256(first)
            packages.finalize(first, 1000)
            self.assertEqual(before, sha256(first))
            self.assertEqual(packages.metadata(first)['Depends'], f'{PACKAGES[1]} (= 20261015.1.1)')


class ReleasePackaging(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='w132d-packaging-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dest = self.root / 'out/candidate'
        self.dest.mkdir(parents=True)
        root_patch = patch.object(release, 'ROOT', self.root)
        root_patch.start()
        self.addCleanup(root_patch.stop)

    def test_flash_bundle_creates_cache_on_a_fresh_runner(self):
        from test_flash import fixture
        manifest = fixture(self.dest)
        image = self.dest / 'w132d.img'
        image.write_bytes((self.dest / 'head.bin').read_bytes() + bytes(1024) +
                          (self.dest / 'system.bin').read_bytes())
        write_json(self.dest / 'image-verification.json', {'sha256': sha256(image),
                                                         'boot_components': manifest['boot_components']})
        current = lock()
        current['layout'] = dict(manifest['layout'], reserved_start_sector=2, reserved_end_sector=4)
        shutil.copytree(ROOT / 'flash', self.root / 'flash')
        source = self.root / 'vendor/rkdeveloptool'
        source.mkdir(parents=True)
        (source / 'fixture.c').write_text('/* Flashing tool source fixture. */\n')
        platforms = read_json(ROOT / 'config/flash-tools.json')['platforms']
        write_json(self.root / 'config/flash-tools.json', {'platforms': platforms})
        binaries = self.root / 'out/flash-tools'
        for platform in platforms:
            directory = self.root / 'tool-inputs' / platform
            directory.mkdir(parents=True)
            executable = directory / 'rkdeveloptool'
            executable.write_text('#!/bin/sh\nexit 1\n')
            executable.chmod(0o755)
            write_json(directory / 'build.json', {'platform': platform, 'source_sha256': digest_tree(source),
                                                  'sha256': sha256(executable)})
            binaries.mkdir(exist_ok=True)
            with tarfile.open(binaries / f'rkdeveloptool-{platform}.tar.gz', 'w:gz') as archive:
                archive.add(directory, arcname=platform)

        def loader(current, work):
            (work / 'LICENSE').write_text('Loader license fixture\n')
            binary = work / 'loader.bin'
            binary.write_bytes(b'USB loader fixture')
            return binary

        self.assertFalse((self.root / 'cache').exists())
        with patch.object(release, 'loader', side_effect=loader):
            release.flash_bundle(self.dest, current, binaries)
        extracted = self.dest / 'extracted'
        with zipfile.ZipFile(self.dest / 'w132d-flash.zip') as archive:
            archive.extractall(extracted)
        result = run([sys.executable, extracted / 'flash.py', extracted, '--dry-run'],
                     capture_output=True, text=True)
        self.assertIn('FLASH_DRY_RUN_OK', result.stdout)
        self.assertEqual((extracted / 'image-head.bin').read_bytes(), image.read_bytes()[:1024])
        self.assertEqual((extracted / 'image-system.bin').read_bytes(), image.read_bytes()[2048:])
        for platform in platforms:
            self.assertTrue((extracted / 'tools' / platform / 'rkdeveloptool').is_file())
            with tarfile.open(self.dest / f'rkdeveloptool-{platform}.tar.gz') as archive:
                self.assertTrue(archive.getmember(platform + '/rkdeveloptool').mode & 0o111)
        self.assertFalse(list((self.root / 'cache').glob('flash-bundle-*')))

    def test_source_archive_creates_cache_on_a_fresh_runner(self):
        (self.root / 'README.md').write_text('Project source fixture\n')
        run(['git', 'init', '-q', self.root])
        run(['git', '-C', self.root, 'add', 'README.md'])
        run(['git', '-C', self.root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
             '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture'])
        commit = output(['git', '-C', self.root, 'rev-parse', 'HEAD'])
        current = lock()
        current['project_commit'] = commit
        for name in ('uboot', 'armbian'):
            current[name]['commit'] = commit
        write_json(self.dest / 'manifest.json', current)
        linux = self.dest / 'linux.tar.xz'
        with tarfile.open(linux, 'w:xz') as archive:
            archive.add(self.root / 'README.md', arcname='linux/README')
        self.assertFalse((self.root / 'cache').exists())
        with patch.object(release, 'fetch', return_value={'linux': linux}), \
                patch.object(release, 'checkout', return_value=self.root):
            release.source_archive(self.dest, current)
        with tarfile.open(self.dest / 'sources.tar.gz') as archive:
            self.assertEqual(set(archive.getnames()), {'linux.tar.xz', 'project.tar', 'uboot.tar',
                                                      'armbian.tar', 'manifest.json'})
            manifest = archive.extractfile('manifest.json')
            assert manifest is not None
            with manifest:
                self.assertEqual(json.load(manifest), current)
            for name, prefix in (('project', 'w132d'), ('uboot', 'uboot'), ('armbian', 'armbian')):
                entry = archive.extractfile(name + '.tar')
                assert entry is not None
                with entry, tarfile.open(fileobj=entry) as sources:
                    self.assertIn(prefix + '/README.md', sources.getnames())
        self.assertFalse(list((self.root / 'cache').glob('release-source-*')))


class Publication(unittest.TestCase):
    @unittest.skipUnless(shutil.which('dpkg'), 'dpkg version comparison is required')
    def test_retention_stale_rejection_and_idempotency(self):
        state = {'channels': {}}
        for n in range(1, 6):
            state = repository.next_state(state, lock(f'20261015.{n}.1'), [])
        self.assertEqual(len(state['channels']['stable']), 3)
        self.assertEqual(repository.next_state(state, lock('20261015.5.1'), []), state)
        with self.assertRaisesRegex(ValueError, 'stale'):
            repository.next_state(state, lock('20261015.4.1'), [])
        with self.assertRaisesRegex(ValueError, 'stale publication task'):
            repository.next_state(state, lock('20261016.4.2'), [])
        with self.assertRaisesRegex(ValueError, 'different package bytes'):
            repository.next_state(state, lock('20261015.5.1'), [{'sha256': 'changed'}])
        before = copy.deepcopy(state)
        for n in range(6, 9):
            state = repository.next_state(state, lock(f'20261015.{n}.1~experimental', 'experimental'), [])
        self.assertEqual(state['channels']['stable'], before['channels']['stable'])
        self.assertEqual(len(state['channels']['experimental']), 2)

    def test_pages_failure_cannot_promote_latest(self):
        with patch.object(release, 'verify', return_value=lock()), patch.object(repository, 'remote_state', return_value={'channels': {}}), patch.object(release, 'run') as gh:
            with self.assertRaisesRegex(ValueError, 'APT deployment'):
                release.latest(Path('/unused'), 'owner/repo', attempts=1)
            gh.assert_not_called()

    def test_latest_waits_for_pages_propagation(self):
        current = lock()
        with patch.object(release, 'verify', return_value=current), patch.object(repository, 'remote_state', side_effect=[{'channels': {}}, {'channels': {'stable': [current]}}]), patch.object(release.time, 'sleep'), patch.object(release, 'output', return_value='v'+current['version'].replace('~','-')), patch.object(release, 'run') as gh:
            release.latest(Path('/unused'), 'owner/repo', attempts=2)
            self.assertIn('--latest', gh.call_args.args[0])

    @unittest.skipUnless(shutil.which('dpkg'), 'dpkg version comparison is required')
    def test_upstream_regression_is_rejected(self):
        current = lock()
        state = repository.next_state({}, current, [])
        for name, tag in [('linux', 'v7.1.20'), ('armbian', 'v26.2.1')]:
            candidate = lock('20261016.101.1')
            candidate[name]['tag'] = tag
            with self.assertRaisesRegex(ValueError, 'upstream version regression'):
                repository.next_state(state, candidate, [])

    def test_downloaded_release_checksums_use_exact_flat_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'debs').mkdir()
            for name in ('manifest.json', 'candidate.json', 'w132d.img', 'debs/kernel.deb'):
                (root / name).write_text(name)
            candidate = {'files': {'manifest.json': {}, 'w132d.img': {}, 'debs/kernel.deb': {}}}
            sums = release.publication_sums(root, candidate)
            self.assertEqual({line.split()[1] for line in sums.splitlines()}, {'manifest.json', 'candidate.json', 'kernel.deb'})
            (root / 'SHA256SUMS').write_text(sums)
            download = root / 'download'
            download.mkdir()
            for path in release.publication_files(root, candidate):
                shutil.copy2(path, download / path.name)
            for line in (download / 'SHA256SUMS').read_text().splitlines():
                digest, name = line.split()
                self.assertEqual(sha256(download / name), digest)

    @unittest.skipUnless(shutil.which('python3') and importlib.util.find_spec('yaml'), 'PyYAML is required for workflow checks')
    def test_workflow_serializes_and_separates_secrets(self):
        workflow = load_build_workflow()
        self.assertEqual(workflow['concurrency']['cancel-in-progress'], 'false')
        self.assertEqual(workflow['permissions']['contents'], 'read')
        self.assertEqual(workflow['on']['schedule'][1]['cron'], '43 2 * * *')
        self.assertEqual(workflow['jobs']['checks']['runs-on'], 'ubuntu-26.04-arm')
        self.assertEqual(workflow['jobs']['compile']['runs-on'], 'ubuntu-26.04-arm')
        for name, job in workflow['jobs'].items():
            if name != 'publish':
                self.assertNotIn('secrets.', str(job))
        steps = workflow['jobs']['publish']['steps']
        archive = next(i for i, x in enumerate(steps) if 'release immutable' in x.get('run', ''))
        sign = next(i for i, x in enumerate(steps) if 'tools/w132d repo' in x.get('run', ''))
        deploy = next(i for i, x in enumerate(steps) if 'actions/deploy-pages' in x.get('uses', ''))
        latest = next(i for i, x in enumerate(steps) if 'release latest' in x.get('run', ''))
        self.assertLess(archive, sign)
        self.assertLess(sign, deploy)
        self.assertLess(deploy, latest)

    @unittest.skipUnless(importlib.util.find_spec('yaml'), 'PyYAML is required for workflow checks')
    def test_workflow_routes_pull_requests_by_changed_paths(self):
        workflow = load_build_workflow()
        self.assertFalse(workflow['on']['pull_request'])
        self.assertIn('tests/**', workflow['on']['push']['paths-ignore'])
        scope = next(step['run'] for step in workflow['jobs']['prepare']['steps'] if step.get('id') == 'scope')

        cases = (
            (('README.md', 'examples/demo.py'), 'none'),
            (('tests/unit/test_board.py', 'README.md'), 'tests'),
            (('tests/unit/test_board.py', 'userpatches/board.sh'), 'build'),
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'repo'
            path = Path(temp) / 'output'
            run(['git', 'init', '-q', root])
            commit = ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                      '-c', 'commit.gpgsign=false']
            run([*commit, 'commit', '-q', '--allow-empty', '-m', 'Base'], cwd=root)
            base = output(['git', 'rev-parse', 'HEAD'], cwd=root)
            env = dict(os.environ, EVENT='pull_request', GITHUB_OUTPUT=str(path))
            run(['bash', '-e', '-c', scope], cwd=root, env=env)
            self.assertEqual(path.read_text(), 'mode=build\n')

            for files, expected in cases:
                with self.subTest(files=files):
                    run(['git', 'checkout', '-q', '--detach', base], cwd=root)
                    for name in files:
                        target = root / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.touch()
                    run(['git', 'add', '--', *files], cwd=root)
                    run([*commit, 'commit', '-q', '-m', 'PR change'], cwd=root)
                    topic = output(['git', 'rev-parse', 'HEAD'], cwd=root)
                    run(['git', 'checkout', '-q', '--detach', base], cwd=root)
                    run([*commit, 'merge', '-q', '--no-ff', '--no-edit', topic], cwd=root)
                    path.write_text('')
                    run(['bash', '-e', '-c', scope], cwd=root, env=env)
                    self.assertEqual(path.read_text(), f'mode={expected}\n')

    @unittest.skipUnless(importlib.util.find_spec('yaml'), 'PyYAML is required for workflow checks')
    def test_pull_request_status_requires_the_selected_jobs_to_succeed(self):
        workflow = load_build_workflow()
        status = workflow['jobs']['pr-status']['steps'][0]['run']
        cases = (
            ('none', 'success', 'skipped', 'skipped', 0),
            ('none', 'failure', 'skipped', 'skipped', 1),
            ('tests', 'success', 'success', 'skipped', 0),
            ('tests', 'success', 'failure', 'skipped', 1),
            ('build', 'success', 'success', 'success', 0),
            ('build', 'success', 'success', 'skipped', 1),
        )
        for mode, prepare, checks, compile_result, expected in cases:
            with self.subTest(mode=mode, prepare=prepare, checks=checks, compile_result=compile_result):
                result = subprocess.run(
                    ['bash', '-e', '-c', status], capture_output=True, text=True,
                    env=dict(os.environ, MODE=mode, PREPARE_RESULT=prepare,
                             CHECKS_RESULT=checks, COMPILE_RESULT=compile_result))
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)


class ImmutablePublication(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.current = lock()
        self.repo = 'owner/repo'
        self.assets = {}
        self.commands = []
        self.existing: dict[str, str | bool] | None = {
            'tag_name': 'v' + self.current['version'],
            'target_commitish': self.current['project_commit'],
            'draft': False, 'prerelease': False,
        }
        write_json(self.root / 'manifest.json', self.current)
        write_json(self.root / 'debs/packages.json', [])
        (self.root / 'debs/kernel.deb').write_bytes(b'sealed package')
        (self.root / 'release-notes.md').write_text('release notes')
        candidate = {'files': {name: {} for name in
                              ('manifest.json', 'debs/packages.json', 'debs/kernel.deb', 'release-notes.md')}}
        write_json(self.root / 'candidate.json', candidate)
        (self.root / 'SHA256SUMS').write_text(release.publication_sums(self.root, candidate))
        self.files = {path.name: path.read_bytes() for path in release.publication_files(self.root, candidate)}
        for mock in (
                patch.object(release, 'verify', return_value=self.current),
                patch.object(repository, 'remote_state', return_value={'channels': {}}),
                patch.object(release, 'run', side_effect=self.gh),
                patch.object(release, 'output', side_effect=lambda args: self.gh(args).stdout.strip())):
            self.enterContext(mock)

    def gh(self, args, **kwargs):
        args = [str(arg) for arg in args]
        self.commands.append(args)
        if args == ['gh', 'api', f'repos/{self.repo}/releases?per_page=100']:
            result = json.dumps([self.existing] if self.existing else [])
        elif args[:2] == ['gh', 'api'] and args[2].startswith(f'repos/{self.repo}/commits/'):
            result = self.current['project_commit']
        elif args[:3] == ['gh', 'release', 'view']:
            result = json.dumps({'assets': [{'name': name} for name in self.assets]})
        elif args[:3] == ['gh', 'release', 'create']:
            self.existing = {'tag_name': args[3], 'target_commitish': self.current['project_commit'],
                             'draft': False, 'prerelease': True}
            result = ''
        elif args[:3] == ['gh', 'release', 'download']:
            name = args[args.index('--pattern') + 1]
            (Path(args[args.index('--dir') + 1]) / name).write_bytes(self.assets[name])
            result = ''
        elif args[:3] == ['gh', 'release', 'upload']:
            path = Path(args[-1])
            self.assertNotIn(path.name, self.assets)
            self.assets[path.name] = path.read_bytes()
            result = ''
        else:
            self.fail(f'Unexpected command: {args}')
        return subprocess.CompletedProcess(args, 0, stdout=result)

    def test_new_stable_release_starts_as_prerelease(self):
        self.existing = None
        release.immutable(self.root, self.repo)
        self.assertEqual(self.assets, self.files)
        create = next(cmd for cmd in self.commands if cmd[:3] == ['gh', 'release', 'create'])
        self.assertIn('--prerelease', create)
        self.assertIn('--latest=false', create)

    def test_retries_reuse_complete_or_partial_assets_in_each_channel(self):
        for channel, prerelease in (('stable', True), ('stable', False), ('experimental', True)):
            for count in (0, 1, len(self.files)):
                with self.subTest(channel=channel, prerelease=prerelease, assets=count):
                    self.current['channel'] = channel
                    self.current['version'] = '20261015.100.1' + ('~experimental' if channel == 'experimental' else '')
                    assert self.existing is not None
                    self.existing['tag_name'] = 'v' + self.current['version'].replace('~', '-')
                    self.existing['prerelease'] = prerelease
                    self.assets = dict(list(self.files.items())[:count])
                    self.commands.clear()
                    release.immutable(self.root, self.repo)
                    self.assertEqual(self.assets, self.files)
                    self.assertFalse(any(cmd[:3] in (['gh', 'release', 'create'], ['gh', 'release', 'edit'])
                                         for cmd in self.commands))
                    uploads = [cmd for cmd in self.commands if cmd[:3] == ['gh', 'release', 'upload']]
                    self.assertEqual(len(uploads), len(self.files) - count)

    def test_experimental_release_cannot_be_promoted(self):
        self.current['channel'] = 'experimental'
        self.current['version'] += '~experimental'
        assert self.existing is not None
        self.existing['tag_name'] = 'v' + self.current['version'].replace('~', '-')
        with self.assertRaisesRegex(ValueError, 'channel mismatch'):
            release.immutable(self.root, self.repo)

    def test_retry_rejects_unexpected_assets(self):
        self.assets['unexpected.txt'] = b'unexpected'
        with self.assertRaisesRegex(ValueError, 'unexpected assets'):
            release.immutable(self.root, self.repo)

    def test_retry_rejects_changed_asset_bytes(self):
        self.assets = dict(self.files)
        self.assets['kernel.deb'] = b'different package'
        with self.assertRaisesRegex(ValueError, 'Immutable release asset mismatch: kernel.deb'):
            release.immutable(self.root, self.repo)


if __name__ == '__main__':
    unittest.main()
