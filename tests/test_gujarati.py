"""Core unit/integration checks (stdlib unittest, no extra dependencies).

Run:  .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gujarati_search.candidate import delete_variants
from gujarati_search.config import Config
from gujarati_search.normalization import normalize, skeleton
from gujarati_search.search import SearchEngine
from gujarati_search.weighted_distance import raw_edit_distance, weighted_distance


class NormalizationTests(unittest.TestCase):
    def test_nfc_and_zero_width(self):
        self.assertEqual(normalize("ક\u093c\u200d"), "ક")
        self.assertEqual(normalize("સ\u200c\u200d્વાગત"), "સ્વાગત")

    def test_nukta_fold(self):
        self.assertEqual(normalize("ફ઼"), "ફ")
        self.assertEqual(normalize("ફ઼લ"), "ફલ")

    def test_danda_pipe_and_digits(self):
        self.assertEqual(normalize("દીન।દીન|૧૨૩"), "દીન દીન 123")

    def test_visual_order_prebase_matra(self):
        self.assertEqual(normalize("ેક"), "કે")
        self.assertEqual(normalize("પેક"), "પેક")

    def test_skeleton_map(self):
        self.assertEqual(skeleton("િીુૂેૈોૌ"), "iiuueeoo")
        self.assertEqual(skeleton("સશષ"), "sss")
        self.assertEqual(skeleton("નણલળતટદડકખગઘચછજઝપફબભ"), "nnllttddkkggccjjppbb")
        self.assertEqual(skeleton("ં ઁ"), "~ ~")
        self.assertEqual(skeleton("સ્વાગત"), "s્વાgt")


class WeightedDistanceTests(unittest.TestCase):
    def test_costs(self):
        cases = [
            ("દિન", "દીન", 0.3),       # short/long matra
            ("હુ", "હું", 0.3),         # add anusvara
            ("સાંતિ", "શાંતિ", 0.4),   # sibilant
            ("પાની", "પાણી", 0.4),     # dental/retroflex
            ("ગર", "ઘર", 0.4),         # aspiration
            ("સવાગત", "સ્વાગત", 0.4), # add virama
            ("ઘર", "ઘરા", 1.0),        # other insertion
        ]
        for a, b, expected in cases:
            with self.subTest(a=a, b=b):
                self.assertAlmostEqual(weighted_distance(a, b), expected, places=5)

    def test_delete_variants_cover_distance_two(self):
        words = ["સ્વાગત", "પાણી", "મંદિર", "પ્રકાશ"]
        for a in words:
            for b in words:
                if raw_edit_distance(a, b) <= 2:
                    self.assertTrue(delete_variants(a, 2) & delete_variants(b, 2))


class SearchBehaviourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = Config.load()
        if not cls.cfg.path("index_db").exists():
            raise unittest.SkipTest("Index not built; run build_index.py first")
        cls.engine = SearchEngine(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        cls.engine.close()

    def test_silent_correction_examples(self):
        expected = {
            "દિન": "દીન",
            "પાની": "પાણી",
            "સવાગત": "સ્વાગત",
        }
        for typo, intended in expected.items():
            with self.subTest(typo=typo):
                resp = self.engine.search(typo, top_n=5, log=False)
                self.assertTrue(resp.expansion.variants)
                self.assertTrue(any(intended in v.text for v in resp.expansion.variants))
                self.assertTrue(resp.results)
                # No correction text in any user-facing field.
                self.assertIsNone(resp.neutral_note)

    def test_valid_words_not_expanded(self):
        for word in ["કેમ છો", "ફલ", "ફળ", "પાણી", "ઘર"]:
            with self.subTest(word=word):
                resp = self.engine.search(word, top_n=5, log=False)
                self.assertEqual(resp.expansion.variants, [])

    def test_variant_limit(self):
        resp = self.engine.search("દિન", log=False)
        self.assertLessEqual(len(resp.expansion.variants), 3)
        self.assertTrue(all(v.confidence < 1.0 for v in resp.expansion.variants))

    def test_normalization_equivalence(self):
        a = self.engine.search("ફ઼લ", log=False)
        b = self.engine.search("ફલ", log=False)
        self.assertEqual([r.id for r in a.results], [r.id for r in b.results])


if __name__ == "__main__":
    unittest.main()
