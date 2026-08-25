import unittest
from types import SimpleNamespace

from creator_scout.core.domain import (
    Profile,
    metric_engagement,
    profile_cache_key,
    profile_from_external_record,
)
from creator_scout.infrastructure.multiplatform import YouTubeProvider as CompatibleYouTubeProvider
from creator_scout.infrastructure.telegram import telegram_reaction_count
from creator_scout.infrastructure.youtube import YouTubeProvider, parse_iso8601_duration


class MultiPlatformTests(unittest.TestCase):
    def test_legacy_multiplatform_import_remains_compatible(self):
        self.assertIs(CompatibleYouTubeProvider, YouTubeProvider)

    def test_youtube_duration_parser_and_shorts_boundary(self):
        self.assertEqual(parse_iso8601_duration("PT2M59S"), 179)
        self.assertEqual(parse_iso8601_duration("PT3M"), 180)
        self.assertEqual(parse_iso8601_duration("PT1H2M3S"), 3723)
        self.assertIsNone(parse_iso8601_duration("bad"))

    def test_youtube_errors_do_not_expose_api_key(self):
        provider = YouTubeProvider("super-secret-key")
        message = provider._safe_error(RuntimeError("failed at ?part=x&key=super-secret-key"))
        self.assertNotIn("super-secret-key", message)

    def test_youtube_discovery_normalizes_channel_and_filters_long_video(self):
        provider = YouTubeProvider("test-key")

        def fake_get(endpoint, **params):
            if endpoint == "search":
                return {
                    "items": [
                        {"id": {"videoId": "short1"}},
                        {"id": {"videoId": "long1"}},
                    ]
                }
            if endpoint == "videos":
                return {
                    "items": [
                        {
                            "id": "short1",
                            "snippet": {
                                "channelId": "channel1",
                                "title": "Примерка",
                                "description": "Три образа",
                                "publishedAt": "2026-01-01T00:00:00Z",
                                "thumbnails": {"high": {"url": "https://i.ytimg.com/short1.jpg"}},
                            },
                            "statistics": {"likeCount": "20", "commentCount": "2", "viewCount": "1000"},
                            "contentDetails": {"duration": "PT45S"},
                        },
                        {
                            "id": "long1",
                            "snippet": {"channelId": "channel2", "title": "Long"},
                            "statistics": {"viewCount": "100"},
                            "contentDetails": {"duration": "PT3M1S"},
                        },
                    ]
                }
            if endpoint == "channels":
                self.assertEqual(params["id"], "channel1")
                return {
                    "items": [
                        {
                            "id": "channel1",
                            "snippet": {"title": "Маша", "customUrl": "@masha", "description": "fashion"},
                            "statistics": {"subscriberCount": "5000", "videoCount": "50"},
                        }
                    ]
                }
            raise AssertionError(endpoint)

        provider._get = fake_get  # type: ignore[method-assign]
        records, provenance, issues = provider.discover(["женские образы"], max_profiles=5)
        self.assertFalse(issues)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["platform"], "youtube")
        self.assertEqual(records[0]["username"], "masha")
        self.assertEqual(records[0]["latest_posts"][0]["url"], "https://www.youtube.com/shorts/short1")
        self.assertEqual(provenance[0]["identity"], "youtube:channel1")

    def test_external_profile_has_namespaced_cache_key(self):
        profile = profile_from_external_record(
            {
                "username": "same_name",
                "url": "https://t.me/same_name",
                "platform": "telegram",
                "external_id": "123",
            }
        )
        self.assertIsNotNone(profile)
        self.assertEqual(profile_cache_key(profile), "telegram__123")

    def test_cross_platform_engagement_uses_views(self):
        profile = Profile(
            "channel",
            "https://youtube.com/channel/x",
            followers=1_000_000,
            platform="youtube",
            external_id="x",
            latest_posts=[{"likesCount": 100, "commentsCount": 20, "viewsCount": 1000}],
        )
        self.assertAlmostEqual(metric_engagement(profile), 0.12)

    def test_telegram_reactions_are_summed(self):
        message = SimpleNamespace(
            reactions=SimpleNamespace(
                results=[
                    SimpleNamespace(count=4),
                    SimpleNamespace(count=7),
                ]
            )
        )
        self.assertEqual(telegram_reaction_count(message), 11)


if __name__ == "__main__":
    unittest.main()
