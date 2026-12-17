import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_session import make_session

from mxbiflow.cogsoma.cogmatrix.assets import files_by_asset


class FilesByAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.session = make_session()
        self.session.start(Path(directory.name) / "data")

    def write(self, path: Path) -> Path:
        assert self.session.data_root is not None
        file = self.session.data_root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x")
        return file

    def test_assets_are_named_without_the_date_and_number(self) -> None:
        stage = self.session.animal_data_path("animal-1") / "s"
        photos = self.session.screenshot_data_path
        result = self.write(stage / "result.jsonl")
        self.write(stage / "notes.jsonl")  # not listed
        first = self.write(photos / "a.png")
        second = self.write(photos / "late" / "b.png")

        files = files_by_asset(
            self.session,
            [self.session.snapshot_path, stage / "result.jsonl", photos],
        )

        assert self.session.data_root is not None
        self.assertEqual(
            files,
            {
                "session.json": self.session.data_root / self.session.snapshot_path,
                "animal-1/s/result.jsonl": result,
                "screenshot/a.png": first,
                "screenshot/late/b.png": second,
            },
        )

    def test_what_was_not_written_is_skipped_and_logged(self) -> None:
        missing = self.session.animal_data_path("animal-1") / "s" / "result.jsonl"

        with self.assertLogs("mxbiflow", "INFO") as logs:
            self.assertEqual(files_by_asset(self.session, [missing]), {})

        self.assertIn(str(missing), "".join(logs.output))

    def test_a_path_outside_the_run_is_refused(self) -> None:
        assert self.session.absolute_data_path is not None
        for path in (
            Path("result.jsonl"),
            Path("animal-1/20000101/1/s/result.jsonl"),
            self.session.absolute_data_path,
        ):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "not in"):
                files_by_asset(self.session, [path])


if __name__ == "__main__":
    unittest.main()
