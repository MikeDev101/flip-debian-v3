"""A mocked decoder must not hide invalid Gallery source paths in a capture."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class PreviewPaths(unittest.TestCase):
    def test_relative_output_directory_still_emits_existing_absolute_paths(self):
        with tempfile.TemporaryDirectory(prefix='flip-preview-paths-') as d:
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),'fixture'],cwd=d,check=True)
            mock=Path(d)/'fixture/mock'
            paths=[]
            for name in ('flip-media.list.gallery','flip-media.gallery-page-0','flip-media.gallery-page-48'):
                for row in (mock/name).read_text().splitlines():
                    source=row.split('\t')[0]
                    if source:
                        path=Path(source);self.assertTrue(path.is_absolute(),source)
                        self.assertTrue(path.is_file(),source);paths.append(path)
            self.assertEqual(len(paths),72)


if __name__=='__main__':unittest.main()
