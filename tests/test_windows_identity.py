import os
import tempfile
import unittest
from tokeneconomizer.plugin import paths


class WindowsIdentityTests(unittest.TestCase):
    def test_local_remote_spellings_share_identity(self):
        expected = 'c:/work/sample/repo'
        self.assertEqual(paths.normalize_remote(r'C:\Work\Sample\Repo'), expected)
        self.assertEqual(paths.normalize_remote(r'C:\\Work\\Sample\\Repo'), expected)
        self.assertEqual(paths.normalize_remote('C:/Work/Sample/Repo.git'), expected)
        self.assertEqual(paths.normalize_remote('git@example.com:Owner/Repo.git'), 'example.com/owner/repo')
        self.assertEqual(paths.normalize_remote('https://example.com/Owner/Repo'), 'example.com/owner/repo')

    def test_state_writers_accept_windows_labels(self):
        from tokeneconomizer.microskills.distiller import Distiller
        from tokeneconomizer.microskills.envfacts import EnvFactsDistiller
        from tokeneconomizer.toolprune.codex import CodexUntoolProfile
        from tokeneconomizer.plugin.repos import _rename_label
        label = r'C:\Work\Sample\Repo'
        with tempfile.TemporaryDirectory() as directory:
            for writer in (Distiller(label), EnvFactsDistiller(label)):
                writer.save(directory)
                self.assertTrue(os.path.isfile(writer._path(directory, label)))
            profile = CodexUntoolProfile(label, directory, fresh=True)
            self.assertNotIn(':', os.path.basename(os.path.dirname(profile.path)))
            _rename_label(directory, label)

    def test_state_files_for_windows_labels_have_windows_valid_names(self):
        # ':' and '\\' are legal in a POSIX file name, so only the name itself shows a file
        # Windows would refuse to create (fix ee1a5e6).
        from tokeneconomizer.microskills.distiller import Distiller
        from tokeneconomizer.microskills.envfacts import EnvFactsDistiller
        from tokeneconomizer.plugin.repos import _rename_label
        label = r'C:\Work\Sample\Repo'
        bad = '<>:"/\\|?*'
        with tempfile.TemporaryDirectory() as directory:
            for writer in (Distiller(label), EnvFactsDistiller(label)):
                name = os.path.basename(writer._path(directory, label))
                self.assertFalse(any(c in name for c in bad), name)
        with tempfile.TemporaryDirectory() as directory:
            moved = os.path.join(directory, 'manual_state')
            os.makedirs(moved)
            with open(os.path.join(moved, 'old__repo.json'), 'w', encoding='utf-8') as file:
                file.write('{"repo": "old/repo"}')
            _rename_label(directory, label)
            (name,) = os.listdir(moved)
            self.assertFalse(any(c in name for c in bad), name)

    def test_repo_labels_are_valid_single_filenames(self):
        from tokeneconomizer.names import repo_filename
        for label in ('owner/repo', r'C:\Work\Repo', 'owner:repo', 'name?bad', ''):
            filename = repo_filename(label) + '.json'
            self.assertFalse(any(c in filename for c in '<>:"/\\|?*'))
            with tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, filename)
                with open(path, 'w', encoding='utf-8') as file:
                    file.write('{}')
                self.assertTrue(os.path.isfile(path))
        self.assertEqual(repo_filename('owner/repo'), 'owner__repo')
        self.assertEqual(repo_filename('.dotfiles'), '.dotfiles')


if __name__ == '__main__':
    unittest.main()
