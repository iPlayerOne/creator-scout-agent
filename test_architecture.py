import ast
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from creator_scout.analysis import Analyzer
from creator_scout.api.execution import DashboardRunConfig, DashboardRunExecutor
from creator_scout.api.run_service import refresh_media_urls
from creator_scout.core.domain import Profile, profile_content_fingerprint
from creator_scout.discovery import cached_candidate_priority, discover_candidates
from creator_scout.infrastructure.cache import Cache
from creator_scout.infrastructure.llm import LLMGateway
from creator_scout.ranking.selection import CandidateSelector, SelectionPolicy
from creator_scout.runs.jobs import JobRepository
from creator_scout.runs.pipeline import reference_analysis_fingerprint


class SelectionTests(unittest.TestCase):
    def test_finalists_are_ranked_and_all_gates_apply(self):
        selector = CandidateSelector(
            analyzer=None,  # type: ignore[arg-type]
            cache=None,  # type: ignore[arg-type]
            seed_profiles=[],
            seed_cards=[],
            input_usernames=set(),
            provenance={},
            policy=SelectionPolicy(5, 65, 0.3, 3, True, frozenset({"wearer"})),
        )
        base = {
            "confidence": 0.8,
            "nearest_reference": "@seed",
            "product_role": "wearer",
            "product_fit": "confirmed",
        }
        selector.candidate_rows = [
            {**base, "handle": "@second", "fit_score": 75},
            {**base, "handle": "@first", "fit_score": 90},
            {**base, "handle": "@uncertain", "fit_score": 95, "product_fit": "uncertain"},
        ]
        self.assertEqual(
            [row["handle"] for row in selector.finalists()],
            ["@first", "@second"],
        )

    def test_generic_review_word_is_not_clothing_product_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            analyzer = Analyzer()
            analyzer._call_json = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
            card = analyzer.profile_card(
                Profile(
                    "food",
                    "https://www.instagram.com/food/",
                    bio="Обзоры ресторанов и кофеен",
                    latest_posts=[{"caption": "Обзор нового меню"}],
                ),
                Cache(Path(directory)),
                vision=False,
            )
        self.assertEqual(card["product_role"], "unknown")

    def test_candidate_analysis_runs_in_parallel_and_keeps_input_order(self):
        lock = threading.Lock()
        active = 0
        peak = 0

        class ParallelAnalyzer:
            def profile_card(self, _profile, _cache, **_kwargs):
                return {
                    "account_type": "creator",
                    "include_in_portrait": True,
                    "product_role": "wearer",
                    "product_role_evidence": ["post"],
                }

            def semantic_match(self, profile, *_args):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.03)
                with lock:
                    active -= 1
                return {
                    "fit_score": 80.0,
                    "confidence": 0.8,
                    "nearest_reference": "@seed",
                    "reason": "fit",
                    "evidence": ["post"],
                    "evidence_items": [{"claim": "fit"}],
                    "scoring_version": "test",
                    "score_breakdown": {},
                    "engagement_rate_median": 1.0,
                    "risks": [],
                    "product_fit": "confirmed",
                    "product_fit_reason": "confirmed",
                    "personalization_hook": "hook",
                    "evidence_post_urls": [profile.url],
                    "match_mode": "test",
                }

        profiles = [Profile(f"candidate-{index}", f"https://instagram.com/candidate-{index}") for index in range(3)]
        selector = CandidateSelector(
            analyzer=ParallelAnalyzer(),  # type: ignore[arg-type]
            cache=None,  # type: ignore[arg-type]
            seed_profiles=[],
            seed_cards=[],
            input_usernames=set(),
            provenance={},
            policy=SelectionPolicy(5, 65, 0.3, 3, True, frozenset({"wearer"})),
            workers=3,
        )
        selector.evaluate(profiles, stop_when_satisfied=False)

        self.assertGreaterEqual(peak, 2)
        self.assertEqual(
            [row["handle"] for row in selector.candidate_rows],
            ["@candidate-0", "@candidate-1", "@candidate-2"],
        )


class ReferenceCacheTests(unittest.TestCase):
    def test_reference_fingerprint_changes_with_content_and_runtime_inputs(self):
        first = Profile(
            "creator",
            "https://instagram.com/creator",
            latest_posts=[{"caption": "first"}],
        )
        changed = Profile(
            "creator",
            "https://instagram.com/creator",
            latest_posts=[{"caption": "changed"}],
        )
        baseline = reference_analysis_fingerprint(
            [first],
            analyzer_signature="prompt-v1",
            vision=True,
            platforms={"instagram"},
        )
        self.assertNotEqual(
            baseline,
            reference_analysis_fingerprint(
                [changed],
                analyzer_signature="prompt-v1",
                vision=True,
                platforms={"instagram"},
            ),
        )
        self.assertNotEqual(
            baseline,
            reference_analysis_fingerprint(
                [first],
                analyzer_signature="prompt-v2",
                vision=True,
                platforms={"instagram"},
            ),
        )

    def test_reference_cache_requires_matching_fingerprint(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Cache(Path(directory))
            cache.save_reference_analysis("matching", {"portrait": {"summary": "cached"}})
            self.assertEqual(
                cache.load_reference_analysis("matching")["portrait"]["summary"],
                "cached",
            )
            self.assertIsNone(cache.load_reference_analysis("different"))

    def test_unavailable_vision_artifact_does_not_repeat_llm_analysis(self):
        profile = Profile("creator", "https://instagram.com/creator")
        with tempfile.TemporaryDirectory() as directory:
            cache = Cache(Path(directory))
            cache.save_card(
                "creator",
                {
                    "_content_fingerprint": profile_content_fingerprint(profile),
                    "_image_restore_failed": True,
                    "analysis_mode": "llm_text",
                    "product_role": "wearer",
                },
            )
            analyzer = Analyzer()
            analyzer._call_json = lambda *_args, **_kwargs: self.fail("LLM must not be called")  # type: ignore[method-assign]
            with patch("creator_scout.analysis.service.PROFILE_CARD_SCHEMA", {"required": []}):
                card = analyzer.profile_card(
                    profile,
                    cache,
                    vision=True,
                    product_role_vision=True,
                )

        self.assertEqual(card["analysis_mode"], "llm_text")


class DiscoveryBoundaryTests(unittest.TestCase):
    def test_cached_candidate_priority_prefers_relevant_russian_creator(self):
        relevant = Profile("relevant", "https://instagram.com/relevant", bio="Русская мода")
        irrelevant = Profile("irrelevant", "https://instagram.com/irrelevant", bio="restaurant")

        class Cards:
            def load_card(self, key):
                if key == "relevant":
                    return {"product_role": "wearer", "language_signals": ["ru"]}
                return {"product_role": "non_relevant", "language_signals": ["en"]}

        self.assertGreater(
            cached_candidate_priority(relevant, Cards(), {"wearer"}),
            cached_candidate_priority(irrelevant, Cards(), {"wearer"}),
        )

    def test_manual_discovery_uses_provider_then_selector(self):
        profile = Profile("candidate", "https://www.instagram.com/candidate/")

        class Provider:
            def profiles(self, handles):
                self.handles = handles
                return [profile], []

        class Selector:
            provenance = {}
            input_usernames = set()

            def evaluate(self, profiles, **_kwargs):
                self.received = profiles

        provider = Provider()
        selector = Selector()
        with tempfile.TemporaryDirectory() as directory:
            cache = Cache(Path(directory))
            discover_candidates(
                args=SimpleNamespace(reuse_cached_candidates=False, candidate_limit=5),
                settings=SimpleNamespace(),  # type: ignore[arg-type]
                enabled_platforms={"instagram"},
                selector=selector,  # type: ignore[arg-type]
                cache=cache,
                issues=[],
                progress=lambda _message: None,
                supplied_handles=["candidate"],
                provider=provider,  # type: ignore[arg-type]
                portrait={},
                target_languages="ru",
                target_geography="RU",
                allowed_product_roles={"wearer"},
                token="token",
                seed_profiles=[],
                project_dir=Path(directory),
            )
        self.assertEqual(provider.handles, ["candidate"])
        self.assertEqual(selector.received, [profile])
        self.assertEqual(selector.provenance["candidate"]["source"], "manual_override")

    def test_instagram_search_is_available_without_telegram(self):
        class ProfileProvider:
            def profiles(self, _handles):
                return [], []

        class SearchProvider:
            def __init__(self):
                self.calls = 0

            def users(self, *_args, **_kwargs):
                self.calls += 1
                return [], []

        class Selector:
            provenance = {}
            input_usernames = set()
            evaluated = set()
            candidate_card_records = []

            def finalists(self):
                return []

            def evaluate(self, _profiles, **_kwargs):
                return None

        search = SearchProvider()
        factories = SimpleNamespace(
            instagram_search=lambda _token: search,
            youtube=None,
            telegram=None,
        )
        args = SimpleNamespace(
            reuse_cached_candidates=False,
            candidate_limit=5,
            benchmark_pool_size=0,
            min_results=3,
            search_rounds=1,
            queries_per_round=1,
            search_limit=2,
        )
        settings = SimpleNamespace(
            product_search_topic="женская одежда",
            platform_candidate_limit=5,
            reuse_discovered_candidates=False,
        )
        with tempfile.TemporaryDirectory() as directory:
            discover_candidates(
                args=args,
                settings=settings,
                enabled_platforms={"instagram"},
                selector=Selector(),  # type: ignore[arg-type]
                cache=Cache(Path(directory)),
                issues=[],
                progress=lambda _message: None,
                supplied_handles=[],
                provider=ProfileProvider(),  # type: ignore[arg-type]
                portrait={"search_terms": ["мода"]},
                target_languages="ru",
                target_geography="RU",
                allowed_product_roles={"wearer"},
                token="token",
                seed_profiles=[],
                project_dir=Path(directory),
                factories=factories,  # type: ignore[arg-type]
            )
        self.assertEqual(search.calls, 1)


class LLMGatewayTests(unittest.TestCase):
    def test_structured_request_stays_inside_gateway(self):
        gateway = LLMGateway(
            SimpleNamespace(
                openai_api_key="",
                profile_model="test-model",
            )
        )

        class Responses:
            def create(self, **request):
                self.request = request
                return SimpleNamespace(output_text='{"answer": "ok"}')

        responses = Responses()
        gateway.client = SimpleNamespace(responses=responses)
        result = gateway.json(
            "system",
            "user",
            "contract",
            {
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
                "additionalProperties": False,
            },
        )
        self.assertEqual(result, {"answer": "ok"})
        self.assertFalse(responses.request["store"])
        self.assertEqual(
            responses.request["text"]["format"]["name"],
            "contract",
        )


class DashboardExecutionTests(unittest.TestCase):
    def test_saved_run_discovers_a_recovered_public_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_dir = Path(directory)
            (cache_dir / "contact_sheets").mkdir()
            (cache_dir / "contact_sheets" / "creator.jpg").write_bytes(b"jpeg")
            job = {
                "id": "abc123def456",
                "status": "completed",
                "result": {"candidates": [{"image_key": "creator", "image_url": ""}]},
            }
            payload = refresh_media_urls(
                job,
                SimpleNamespace(web_cache_dir=cache_dir),  # type: ignore[arg-type]
            )
        self.assertEqual(
            payload["result"]["candidates"][0]["image_url"],
            "/api/runs/abc123def456/media/creator",
        )

    def test_benchmark_mode_is_an_explicit_bounded_cli_option(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executor = DashboardRunExecutor(
                DashboardRunConfig(
                    project_dir=root,
                    web_runs_dir=root / "runs",
                    web_cache_dir=root / "cache",
                    max_seeds=10,
                    max_run_seconds=900,
                    candidate_limit=25,
                    search_rounds=4,
                    min_results=5,
                    enabled_platforms="instagram",
                    fresh_runs=False,
                    use_cached_seeds=False,
                    reuse_cached_candidates=False,
                    benchmark_pool_size=20,
                ),
                JobRepository(root / "jobs.sqlite3"),
                lambda _path, _run_id: {},
            )
            request = SimpleNamespace(
                source_type="sheet",
                target_languages="ru",
                target_geography="RU",
                benchmark_mode=True,
            )
            command = executor.build_command("abc123", request, [], "https://example.test/sheet")
        flag = command.index("--benchmark-pool-size")
        self.assertEqual(command[flag + 1], "20")
        self.assertIn("abc123", command[command.index("--output-dir") + 1])


class PackageBoundaryTests(unittest.TestCase):
    def test_core_does_not_import_frameworks_or_provider_sdks(self):
        core_dir = Path(__file__).parent / "creator_scout" / "core"
        forbidden = {"fastapi", "openai", "apify_client", "multiplatform"}
        imported: set[str] = set()
        for path in core_dir.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
        self.assertFalse(imported & forbidden)

    def test_asgi_entry_point_contains_no_business_logic(self):
        source = (Path(__file__).parent / "web_app.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        self.assertEqual(functions, [])


if __name__ == "__main__":
    unittest.main()
