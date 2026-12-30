import unittest

from app.modules.git_eol.service import GitEolService


class GitEolSpaceOnlyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = GitEolService()

    def test_space_tab_changes_are_detected_displayed_and_restored(self) -> None:
        cases = (
            (b" \n", b"\t\n"),
            (b"\t\n", b" \n"),
            (b" \n", b" \t\n"),
            (b"\t\n", b"\t \n"),
            (b"\n", b" \n"),
            (b"  left right \n", b"\tleft right\t\n"),
        )
        for base, source in cases:
            with self.subTest(base=base, source=source):
                stats = self.service._diff_stats(base, source)
                self.assertEqual(stats.space_only_lines, 1)

                base_lines = self.service._split_lines(base)
                source_lines = self.service._split_lines(source)
                rows, display_stats = self.service._build_side_by_side_rows(base_lines, source_lines)
                self.assertEqual(display_stats["space_only"], 1)
                self.assertEqual(rows[0]["type"], "replace")

                self.assertEqual(self.service._restore_space_only_lines(base_lines, source_lines), [1])
                self.assertEqual(self.service._join_lines(source_lines), base)

    def test_content_changes_are_not_space_only(self) -> None:
        for source in (b"left\tright\n", b"left wrong\n", b"leftright\n"):
            with self.subTest(source=source):
                self.assertEqual(self.service._diff_stats(b"left right\n", source).space_only_lines, 0)

    def test_restoring_space_tab_change_preserves_other_edits(self) -> None:
        base = b" left\nold value\n"
        source = b"\tleft\nnew value\n"
        base_lines = self.service._split_lines(base)
        source_lines = self.service._split_lines(source)

        self.assertEqual(self.service._restore_space_only_lines(base_lines, source_lines), [1])
        self.assertEqual(self.service._join_lines(source_lines), b" left\nnew value\n")

    def test_repeated_whitespace_lines_are_aligned_as_space_only(self) -> None:
        base = b" \n \ncode\n"
        source = b"\t\n \ncode\n"
        self.assertEqual(self.service._diff_stats(base, source).space_only_lines, 1)

        base_lines = self.service._split_lines(base)
        source_lines = self.service._split_lines(source)
        rows, display_stats = self.service._build_side_by_side_rows(base_lines, source_lines)
        self.assertEqual(display_stats["space_only"], 1)
        self.assertEqual(rows[0]["type"], "replace")
        self.assertEqual(self.service._restore_space_only_lines(base_lines, source_lines), [1])
        self.assertEqual(self.service._join_lines(source_lines), base)


if __name__ == "__main__":
    unittest.main()
