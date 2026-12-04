import unittest

from markdown import markdown

from hooks.video_embeds import VideoURLExtension, player_url


class VideoEmbedTests(unittest.TestCase):
    def test_platform_playback_pages(self):
        cases = (
            ("https://www.youtube.com/watch?v=PNvNU3zQwWQ&si=token",
             "https://www.youtube.com/embed/PNvNU3zQwWQ"),
            ("https://youtu.be/PNvNU3zQwWQ?t=1m30s",
             "https://www.youtube.com/embed/PNvNU3zQwWQ?start=90"),
            ("https://www.youtube.com/shorts/PNvNU3zQwWQ",
             "https://www.youtube.com/embed/PNvNU3zQwWQ"),
            ("https://www.douyin.com/video/7712677756416806272",
             "https://open.douyin.com/player/video?vid=7712677756416806272&autoplay=0&mode=pc"),
            ("https://www.douyin.com/user/self?modal_id=7712677756416806272",
             "https://open.douyin.com/player/video?vid=7712677756416806272&autoplay=0&mode=pc"),
            ("https://open.douyin.com/player/video?vid=7712677756416806272&autoplay=1",
             "https://open.douyin.com/player/video?vid=7712677756416806272&autoplay=1&mode=pc"),
            ("https://www.bilibili.com/video/BV1B7411m7LV/?p=2&t=30",
             "https://player.bilibili.com/player.html?bvid=BV1B7411m7LV&autoplay=0&p=2&t=30"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(player_url(source), expected)

    def test_other_and_existing_player_urls_stay_unchanged(self):
        for url in (
            "assets/files/demo.mp4",
            "https://www.youtube.com/embed/PNvNU3zQwWQ?start=12",
            "https://www.youtube.com/watch?v=invalid",
            "https://youtube.com.example.org/watch?v=PNvNU3zQwWQ",
        ):
            with self.subTest(url=url):
                self.assertEqual(player_url(url), url)

    def test_douyin_markdown_uses_desktop_player_by_default(self):
        url = "https://www.douyin.com/video/7712677756416806272"
        source = f"![type:video]({url})"
        html = markdown(source, extensions=[VideoURLExtension("type:video")])
        self.assertIn("vid=7712677756416806272&amp;autoplay=0&amp;mode=pc", html)

    def test_douyin_urls_without_video_id_render_as_links(self):
        for url in (
            "https://www.douyin.com/?recommend=1",
            "https://v.douyin.com/example/",
            "https://open.douyin.com/player/video?autoplay=0",
        ):
            with self.subTest(url=url):
                html = markdown(f"![type:video]({url})", extensions=[VideoURLExtension("type:video")])
                self.assertIn(f'<a href="{url}">在抖音打开</a>', html)
                self.assertNotIn("<img", html)

    def test_linked_fallback_preserves_outer_link(self):
        source = "[![type:video](https://www.douyin.com/?recommend=1)](https://www.douyin.com/)"
        html = markdown(source, extensions=[VideoURLExtension("type:video")])
        self.assertIn('<a href="https://www.douyin.com/"><span>在抖音打开</span></a>', html)

    def test_only_marked_images_are_converted(self):
        watch = "https://www.youtube.com/watch?v=PNvNU3zQwWQ"
        source = f"![type:video]({watch})\n\n[原视频]({watch})\n\n![图片]({watch})"
        html = markdown(source, extensions=[VideoURLExtension("type:video")])
        self.assertIn('src="https://www.youtube.com/embed/PNvNU3zQwWQ"', html)
        self.assertIn(f'href="{watch}"', html)
        self.assertIn(f'alt="图片" src="{watch}"', html)
