import unittest
from datetime import date, timedelta

from refresh import Candidate, advance_candidate_streak, parse_feed, render_playlist


class RefreshTest(unittest.TestCase):
    def test_candidate_needs_two_consecutive_successful_runs(self):
        states = {}
        candidate = Candidate("CCTV-1", "央视", "https://new.example/live.m3u8", "best-fan")

        today = date(2026, 11, 28)
        first = advance_candidate_streak(candidate.url, True, states, today)
        self.assertFalse(first)
        self.assertEqual(states[candidate.url]["passes"], 1)

        same_day = advance_candidate_streak(candidate.url, True, states, today)
        self.assertFalse(same_day)

        second = advance_candidate_streak(candidate.url, True, states, today + timedelta(days=1))
        self.assertTrue(second)
        self.assertEqual(states[candidate.url]["passes"], 2)

    def test_failed_run_resets_candidate_streak(self):
        states = {"https://new.example/live.m3u8": {"passes": 1}}
        candidate = Candidate("CCTV-1", "央视", "https://new.example/live.m3u8", "best-fan")

        today = date(2026, 11, 28)
        advance_candidate_streak(candidate.url, False, states, today)
        advance_candidate_streak(candidate.url, True, states, today + timedelta(days=1))

        self.assertEqual(states[candidate.url]["passes"], 1)

    def test_render_preserves_channel_names_and_groups(self):
        channels = [
            Candidate("CCTV-1", "央视", "https://one.example/live.m3u8", "base"),
            Candidate("山东卫视", "省级卫视", "https://two.example/live.m3u8", "base"),
        ]

        playlist = render_playlist(channels)

        self.assertEqual(
            playlist,
            "#EXTM3U\n"
            '#EXTINF:-1 tvg-name="CCTV-1" group-title="央视",CCTV-1\n'
            "https://one.example/live.m3u8\n"
            '#EXTINF:-1 tvg-name="山东卫视" group-title="省级卫视",山东卫视\n'
            "https://two.example/live.m3u8\n",
        )

    def test_feed_parser_keeps_chinese_tv_groups_and_http_sources(self):
        playlist = (
            "#EXTM3U\n"
            '#EXTINF:-1 group-title="央视频道",CCTV 1\n'
            "https://one.example/live.m3u8\n"
            '#EXTINF:-1 group-title="央视",CCTV-5+\n'
            "https://two.example/live.m3u8\n"
            '#EXTINF:-1 group-title="央视",CCTV-1\n'
            "file:///tmp/not-a-stream\n"
            '#EXTINF:-1 group-title="央视",CCTV-1\n'
            "https://user:pass@three.example/live.m3u8\n"
            '#EXTINF:-1 group-title="电影频道",动作电影\n'
            "https://movie.example/live.m3u8\n"
        )

        result = parse_feed(playlist, "test")

        self.assertEqual(
            result,
            [
                Candidate("CCTV-1", "央视频道", "https://one.example/live.m3u8", "test"),
                Candidate("CCTV-5+", "央视", "https://two.example/live.m3u8", "test"),
            ],
        )

    def test_render_keeps_multiple_lines_for_vstv_to_merge(self):
        channels = [
            Candidate("CCTV-1", "央视", "https://one.example/live.m3u8", "best-fan"),
            Candidate("CCTV-1", "央视", "https://two.example/live.m3u8", "cs3306"),
        ]

        playlist = render_playlist(channels)

        self.assertEqual(playlist.count('tvg-name="CCTV-1"'), 2)
        self.assertIn("https://one.example/live.m3u8", playlist)
        self.assertIn("https://two.example/live.m3u8", playlist)

    def test_empty_candidate_feed_never_qualifies_for_replacement(self):
        states = {}

        first = advance_candidate_streak("https://new.example/live.m3u8", False, states)
        second = advance_candidate_streak("https://new.example/live.m3u8", False, states)

        self.assertFalse(first)
        self.assertFalse(second)
        self.assertEqual(states["https://new.example/live.m3u8"]["passes"], 0)


if __name__ == "__main__":
    unittest.main()
