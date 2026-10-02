"""Packaging contract tests; not a substitute for compiling/installing on Windows."""
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

import build
sys.path.insert(0, str(build.ROOT/'scripts'))
import platform_runtime


class InstallerTests(unittest.TestCase):
    def test_source_contains_installer(self):
        self.assertIn(build.ROOT/'desktop/windows/installer.iss', build.source_files())
        self.assertIn(build.ROOT/'desktop/assets/BookBridgeWarm.png',build.source_files())
        self.assertIn("'--add-data',str(ROOT/'desktop/assets/BookBridgeWarm.png')",(build.ROOT/'desktop/windows/build.py').read_text())

    def test_developer_path_has_no_required_drive(self):
        entry = (build.ROOT/'desktop/windows/BUILD.cmd').read_text(encoding='utf-8')
        self.assertNotIn('D:', entry)

    def test_installer_safety_contract(self):
        source = (build.ROOT/'desktop/windows/installer.iss').read_text(encoding='utf-8')
        for setting in ('DisableDirPage=no', 'UsePreviousAppDir=yes', 'PrivilegesRequired=lowest',
                        'CloseApplications=no', 'RestartApplications=no',
                        'Local\\Wenxianqiao.Desktop,Local\\Wenxianqiao.Engine',
                        "DirExists('D:\\')", '{localappdata}\\Programs\\Wenxianqiao'):
            self.assertIn(setting, source)
        self.assertNotIn('[UninstallDelete]', source)
        self.assertNotIn('[InstallDelete]', source)
        self.assertNotIn('taskkill', source.lower())

    def test_compiler_explicit_unicode_path(self):
        with tempfile.TemporaryDirectory(prefix='安装 编译 ') as root:
            path = Path(root)/'ISCC.exe'
            path.touch()
            self.assertEqual(build.find_compiler(path), path.resolve())
            with self.assertRaises(FileNotFoundError):
                build.find_compiler(path.parent/'missing.exe')

    def test_compiler_absence_is_actionable(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(build.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(FileNotFoundError, '--iscc'):
                build.find_compiler()

    def test_compiler_detects_current_user_install(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/'Programs/Inno Setup 6/ISCC.exe'
            path.parent.mkdir(parents=True)
            path.touch()
            with patch.dict(os.environ, {'LOCALAPPDATA':root}, clear=True), patch.object(build.shutil, 'which', return_value=None):
                self.assertEqual(build.find_compiler(), path.resolve())

    def test_compile_requires_real_output_and_keeps_path_arguments(self):
        with tempfile.TemporaryDirectory(prefix='中文 path ') as root:
            output = Path(root)
            app = output/'app'
            with patch.object(build, 'run') as run:
                with self.assertRaisesRegex(RuntimeError, 'output_missing'):
                    build.compile_installer(output/'ISCC.exe', app, output, output/'icon.ico')
                args = run.call_args.args[0]
                self.assertIn(f'/DAppSource={app.resolve()}', args)

    def test_compile_never_overwrites_existing_installer(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root)
            (output/f'Wenxianqiao-{build.VERSION}-windows-x64-Setup.exe').touch()
            with patch.object(build, 'run') as run, self.assertRaises(FileExistsError):
                build.compile_installer(output/'ISCC.exe', output/'app', output, output/'icon.ico')
            run.assert_not_called()

    def test_guard_native_name_and_handle_lifetime(self):
        create = Mock(return_value=object())
        with patch.object(platform_runtime.os, 'name', 'nt'), patch.dict(sys.modules, {'win32event':types.SimpleNamespace(CreateMutex=create)}):
            handle = platform_runtime.installer_guard('Engine')
        self.assertIs(handle, create.return_value)
        create.assert_called_once_with(None, False, 'Local\\Wenxianqiao.Engine')

    def test_guard_mac_noop_and_role_validation(self):
        with patch.object(platform_runtime.os, 'name', 'posix'):
            self.assertIsNone(platform_runtime.installer_guard('Desktop'))
        with self.assertRaises(ValueError):
            platform_runtime.installer_guard('arbitrary')


if __name__ == '__main__':
    unittest.main()
