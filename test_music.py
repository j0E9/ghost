import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import music


class PlaylistTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        album = self.root / "Night Owls" / "Blue-Hour"
        album.mkdir(parents=True)
        self.song = album / "01.flac"
        self.song.touch()
        (album / "02.mp3").mkdir()
        (self.root / "Other.mp3").touch()
        for target, value in [("music.system.user_folders", {"Music": str(self.root)}),
                              ("music.files.HOME", self.root)]:
            mock = patch(target, return_value=value) if isinstance(value, dict) else patch(target, str(value))
            mock.start()
            self.addCleanup(mock.stop)

    def request(self, phrase):
        return music.run(music.parse(phrase), {".mp3", ".flac"}, Mock())

    @patch("music.system.open_path")
    def test_create(self, player):
        for _ in range(2):
            self.assertIn("1 track", self.request("make a playlist of night owls"))
        lists = list(self.root.glob("*.m3u8"))
        self.assertEqual(len(lists), 2)
        self.assertEqual(lists[0].read_text(encoding="utf8").splitlines(), ["#EXTM3U", str(self.song)])
        player.assert_not_called()

    @patch("music.system.open_path")
    def test_play(self, player):
        for text, count in [("play my music", 2), ("play the album blue hour", 1),
                            ("play night owls", 1), ("play music by night owls", 1)]:
            self.request(text)
            path = Path(player.call_args.args[0])
            self.addCleanup(path.unlink)
            self.assertEqual(len(path.read_text(encoding="utf8").splitlines()), count + 1)
        self.assertIsNone(self.request("play missing artist"))
        self.assertEqual(player.call_count, 4)

    def test_other_commands(self):
        for phrase in ("play the song yesterday", "play music", "play some jazz", "play a movie",
                       "play queen on spotify", "play my music then open gmail"):
            self.assertIsNone(music.parse(phrase), phrase)
