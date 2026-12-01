"""Regression checks for the local SystemOne adapter."""
import json
import contextlib
import io
import os
from pathlib import Path
import runpy
import unittest
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

ADAPTER = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/local_decision.py"))


class LocalDecisionTests(unittest.TestCase):
    def test_numpy_native_failure_is_preserved_without_attempting_torch(self):
        check = ADAPTER['check_dependencies']
        native_error = RuntimeError('NumPy baseline is not supported by this CPU')
        with patch.dict(check.__globals__, {'importlib': SimpleNamespace(import_module=Mock(side_effect=native_error))}), \
                contextlib.redirect_stderr(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, 'baseline'):
                check()
            check.__globals__['importlib'].import_module.assert_called_once_with('numpy')
            self.assertNotIn('PyTorch and NumPy interoperability', output.getvalue())

    def test_dependency_check_imports_numpy_once_before_torch_and_checks_tensor_bridge(self):
        check = ADAPTER['check_dependencies']
        values = object()
        numpy = SimpleNamespace(__version__='2.3.5', float32=object(),
                                arange=Mock(return_value=values), dot=Mock(return_value=14.0))
        torch = Mock(__version__='2.9.1+cpu')
        torch.from_numpy.return_value.sum.return_value.item.return_value = 6.0
        modules = Mock(side_effect=lambda name: {'numpy': numpy, 'torch': torch}[name])
        with patch.dict(check.__globals__, {'importlib': SimpleNamespace(import_module=modules)}), \
                contextlib.redirect_stderr(io.StringIO()):
            check()
        self.assertEqual([call.args[0] for call in modules.call_args_list], ['numpy', 'torch'])
        torch.from_numpy.assert_called_once_with(values)

    def test_windows_runtime_paths_are_normalized_before_native_imports(self):
        prepare = ADAPTER['prepare_local_runtime']
        paths = [r'\\?\C:\用户\local-model\python', r'\\?\UNC\server\share\python', '']
        with patch('sys.platform', 'win32'), patch('sys.path', paths.copy()), patch.dict(os.environ, {}, clear=True):
            prepare()
            self.assertEqual(sys.path, [r'C:\用户\local-model\python', r'\\server\share\python', ''])
            self.assertEqual(os.environ['HF_HUB_OFFLINE'], '1')
            self.assertEqual(os.environ['TRANSFORMERS_OFFLINE'], '1')
            self.assertEqual(os.environ['OMP_NUM_THREADS'], '1')
            self.assertEqual(os.environ['MKL_NUM_THREADS'], '1')

    def test_runtime_check_rejects_failure_after_successful_first_inference(self):
        load = ADAPTER['load_reranker']
        reranker = Mock()
        reranker.rank.side_effect = [[0.5], [0.5, float('nan')]]
        with patch.dict(sys.modules, {'local_reranker': SimpleNamespace(LocalReranker=Mock(return_value=reranker))}), \
                patch.dict(load.__globals__, {'check_dependencies': Mock(), 'check_cpu_operators': Mock()}), \
                patch('sys.path', sys.path.copy()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'invalid scores'):
                load('weights')
        self.assertEqual(reranker.rank.call_count, 2)

    def test_runtime_check_covers_padding_longer_inputs_and_uncached_repeat(self):
        load = ADAPTER['load_reranker']
        reranker = Mock()
        reranker.rank.side_effect = lambda query, passages: [0.5] * len(passages)
        with patch.dict(sys.modules, {'local_reranker': SimpleNamespace(LocalReranker=Mock(return_value=reranker))}), \
                patch.dict(load.__globals__, {'check_dependencies': Mock(), 'check_cpu_operators': Mock()}), \
                patch('sys.path', sys.path.copy()), contextlib.redirect_stderr(io.StringIO()):
            self.assertIs(load('weights'), reranker)
        calls = reranker.rank.call_args_list
        self.assertEqual(len({call.args[0] for call in calls}), 3)
        self.assertEqual([len(call.args[1]) for call in calls], [1, 2, 1])
        self.assertGreater(len(calls[1].args[1][1]), len(calls[1].args[1][0]))

    def test_runtime_check_needs_no_deepseek_and_exits_after_inference(self):
        reranker = SimpleNamespace(device='cpu')
        main = ADAPTER['main']
        with patch('sys.argv', ['adapter', '--check-runtime', '--reranker-dir', 'local-weights']), \
                patch.dict(main.__globals__, {'load_reranker': Mock(return_value=reranker),
                                             'DeepSeekQueryPlanner': Mock(side_effect=AssertionError('must stay offline'))}), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            main()
        self.assertEqual(json.loads(output.getvalue()), {'status': 'ok', 'device': 'cpu'})

    def test_managed_readiness_is_emitted_only_after_successful_inference(self):
        main = ADAPTER['main']
        server = Mock(server_port=12345)
        server.__enter__ = Mock(return_value=server)
        server.__exit__ = Mock(return_value=False)
        with patch('sys.argv', ['adapter', '--managed-stdio', '--reranker-dir', 'weights']), \
                patch.dict(os.environ, {'SAG_ADAPTER_TOKEN': 'test-token'}), \
                patch.dict(main.__globals__, {'load_reranker': Mock(side_effect=RuntimeError('missing DLL')),
                                             'ThreadingHTTPServer': Mock(return_value=server), 'Thread': Mock()}), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, 'missing DLL'):
                main()
            self.assertEqual(output.getvalue(), '')
        with patch('sys.argv', ['adapter', '--managed-stdio', '--reranker-dir', 'weights']), \
                patch.dict(os.environ, {'SAG_ADAPTER_TOKEN': 'test-token'}), \
                patch.dict(main.__globals__, {'load_reranker': Mock(return_value=object()),
                                             'ThreadingHTTPServer': Mock(return_value=server), 'Thread': Mock()}), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            main()
            self.assertEqual(output.getvalue(), 'SAG_READY 12345\n')

    def test_numbered_model_scores_restore_requested_ids(self):
        questions = {
            key: {"type": "noul", "instructions": {"question": "criterion", "candidate_passage": passage}}
            for key, passage in (("candidate_78", "one"), ("candidate_12", "two"))
        }
        model = "local-model"
        request, ids = ADAPTER["build_model_request"](
            {"model": model, "state": "query", "questions": questions}, model
        )
        content = json.loads(request["messages"][1]["content"])
        candidates = content["question_groups"][0]["candidates"]
        self.assertEqual(candidates["1"]["candidate_passage"], "one")
        self.assertEqual(candidates["2"]["candidate_passage"], "two")
        reply = {"done": True, "done_reason": "stop", "message": {"content": '{"2":3,"1":0}'}}
        run_model = ADAPTER["run_model"]
        with patch.dict(run_model.__globals__, {"call_ollama": lambda *_args: reply}):
            scores = run_model(request, ids, 5)["answers"]
        self.assertEqual(scores["candidate_78"]["noul"], 0.05)
        self.assertEqual(scores["candidate_12"]["noul"], 0.95)

    def test_weak_batch_preserves_semantic_order(self):
        scores = ADAPTER["combine_hybrid_scores"](
            {"candidate_78": {"noul": 0.05}, "candidate_12": {"noul": 0.25}},
            {"candidate_78": 0.95, "candidate_12": 0.90, "unjudged": 0.85},
        )
        self.assertGreater(scores["candidate_78"]["noul"], scores["candidate_12"]["noul"])
        self.assertGreater(scores["candidate_12"]["noul"], scores["unjudged"]["noul"])

    def test_plausible_evidence_outranks_high_similarity_distractors(self):
        scores = ADAPTER["combine_hybrid_scores"](
            {"evidence": {"noul": 0.65}, "distractor": {"noul": 0.05}},
            {"evidence": 0.65, "distractor": 0.95, "unjudged": 0.90},
        )
        self.assertGreater(scores["evidence"]["noul"], scores["unjudged"]["noul"])
        self.assertGreater(scores["unjudged"]["noul"], scores["distractor"]["noul"])

    def test_deepseek_chat_uses_json_object_and_configured_endpoint(self):
        planner = ADAPTER["DeepSeekQueryPlanner"](
            "gateway-model", 5, "https://gateway.example/v1/chat/completions", "fixture-token", False,
        )
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"choices": [{
            "finish_reason": "stop", "message": {"content": '{"queries":["earlier record","later record"]}'},
        }]}).encode()
        http = planner.generate.__func__.__globals__["http"]
        with patch.object(http.client, "HTTPSConnection", return_value=connection) as connect:
            self.assertEqual(planner.facets("question"), ("earlier record", "later record"))
            self.assertEqual(planner.followup("question", {"previously_retrieved_evidence": [
                {"title": "private title", "passage": "private passage"},
            ]}), "")
        connect.assert_called_once_with("gateway.example", None, timeout=5)
        method, path, raw, headers = connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer fixture-token")
        self.assertEqual(json.loads(raw)["response_format"], {"type": "json_object"})
        connection.close.assert_called_once()

    def test_deepseek_failure_preserves_bge_scores(self):
        planner = ADAPTER["DeepSeekQueryPlanner"](
            "gateway-model", 5, "http://127.0.0.1/chat/completions", None, True,
        )
        connection = Mock()
        connection.getresponse.return_value.status = 429
        http = planner.generate.__func__.__globals__["http"]
        with patch.object(http.client, "HTTPConnection", return_value=connection), self.assertLogs(level="WARNING"):
            self.assertEqual(planner.rerank(None, "question", {}, ["document"], [0.8]), [0.8])
        self.assertNotIn("Authorization", connection.request.call_args.args[3])

    def test_followup_requires_a_bridge_named_in_the_evidence(self):
        planner = ADAPTER["LocalQueryPlanner"]("local-planner", 5)
        state = {
            "previously_retrieved_evidence": [
                {"title": "Dana", "passage": "Dana was born in Temple Grove."}
            ]
        }
        original = "Which county is Dana's birthplace in?"
        with patch.object(planner, "generate", return_value={
            "bridge": "Temple Grove", "query": "Which county is Temple Grove in?",
        }):
            self.assertEqual(planner.followup(original, state), "Which county is Temple Grove in?")
        with patch.object(planner, "generate", return_value={
            "bridge": "Riverside", "query": "Which county is Riverside in?",
        }):
            self.assertEqual(planner.followup(original, state), "")

    def test_transient_planner_failure_keeps_base_scores_and_allows_retry(self):
        planner = ADAPTER["LocalQueryPlanner"]("local-planner", 5)
        ollama = [
            TimeoutError(),
            {"done_reason": "stop", "message": {"content": '["earlier record","later record"]'}},
        ]
        with patch.dict(planner.generate.__func__.__globals__, {"call_ollama": Mock(side_effect=ollama)}):
            with self.assertLogs(level="WARNING"):
                self.assertEqual(planner.rerank(None, "question", {}, ["document"], [0.8]), [0.8])
            self.assertEqual(planner.facets("question"), ("earlier record", "later record"))

    def test_linked_evidence_requires_an_exact_title_and_confident_source(self):
        rerank = ADAPTER["promote_linked_evidence"]
        state = {"previously_retrieved_evidence": [
            {"title": "Launch checklist", "passage": "Inez Brooks handles approvals.",
             "previous_jev_score": 0.95},
            {"title": "Other project", "passage": "Dana North handles reports.",
             "previous_jev_score": 0.45},
        ]}
        scores = rerank([0.1, 0.2, 0.3, 0.95],
                        [("Inez Brooks (coordinator).md", ""), ("Inez Bro", ""),
                         ("Dana North", ""), ("Launch checklist", "")],
                        state)
        self.assertGreater(scores[0], 0.5)
        self.assertEqual(scores[1:], [0.2, 0.3, 0.95])

    def test_linked_candidate_is_kept_even_before_the_first_expansion(self):
        rerank = ADAPTER["promote_linked_evidence"]
        scores = rerank([0.6, 0.01, 0.21], [
            ("Delta project", "Inez Brooks coordinates the project."),
            ("Inez Brooks", "Inez is based in Wuhan."),
            ("Background", "Other information."),
        ], {})
        self.assertGreater(scores[1], scores[2])

    def test_expansion_prioritizes_grounded_query_and_caps_the_list(self):
        planner = ADAPTER["LocalQueryPlanner"]("local-planner", 5)
        candidates = [("Background", "A distractor."), ("Dana", "Born in Temple Grove.")]
        with patch.object(planner, "followup", return_value="Temple Grove county") as next_query:
            with patch.object(planner, "facets", return_value=(
                "original", "Temple Grove county", "Dana birthplace", "county records", "other",
            )):
                proposals = planner.expansion_queries("original", candidates, [0.1, 0.9])
        self.assertEqual(proposals, ["Temple Grove county", "Dana birthplace", "county records"])
        self.assertEqual(next_query.call_args.args[1]["previously_retrieved_evidence"][0]["title"], "Dana")

    def test_a_large_score_drop_does_not_discard_the_same_bridge_passage(self):
        rerank = ADAPTER["promote_linked_evidence"]
        state = {"previously_retrieved_evidence": [
            {"title": "Dana", "passage": "Born in Temple Grove.", "previous_jev_score": 0.6},
        ]}
        scores = rerank([0.001, 0.04, 0.001], [
            ("Dana", "Born in Temple Grove."),
            ("Dana", "Born in Temple Grove."),
            ("Dana", "Moved in 1984."),
        ], state)
        self.assertEqual(scores, [0.45, 0.04, 0.001])

    def test_multiple_source_titles_can_corroborate_a_bridge(self):
        rerank = ADAPTER["promote_linked_evidence"]
        candidates = [
            ("Source one", "The audit was completed by Inez Brooks."),
            ("Source two", "Inez Brooks chairs the panel."),
            ("Inez Brooks", "Inez moved to Wuhan."),
            ("Irrelevant", "This is unrelated."),
        ]
        scores = rerank([0.4, 0.39, 0.01, 0.04], candidates, {}, corroborate=True)
        self.assertEqual(scores, [0.4, 0.39, 0.45, 0.04])
        candidates[1] = ("Source one", candidates[1][1])
        scores = rerank([0.4, 0.39, 0.01, 0.04], candidates, {}, corroborate=True)
        self.assertEqual(scores[2], 0.01)


if __name__ == "__main__":
    unittest.main()
