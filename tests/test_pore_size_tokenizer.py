"""Unit tests for pore_size_tokenizer including  byte-offset alignment."""

from __future__ import annotations

import unittest

from membrane_filter_query.pore_size_tokenizer import PoreSizeTokenizerService


class TestPoreSizeTokenizer(unittest.TestCase):
    """Independent tests for mixed micron/mesh/diameter tokenization."""

    def setUp(self) -> None:
        self.svc = PoreSizeTokenizerService(
            polymer_aliases={
                "PTFE": ["ptfe", "聚四氟乙烯", "疏水ptfe", "亲水ptfe"],
                "MCE": ["mce", "混合纤维素酯", "混纤"],
                "NYLON66": ["nylon66", "尼龙66", "尼龙"],
                "PES": ["pes", "聚醚砜"],
                "PP": ["pp", "聚丙烯"],
            },
            solvent_aliases={
                "ACETONE": ["丙酮", "阿西酮", "acetone"],
                "ETHYL_ACETATE": ["乙酸乙酯", "etoac"],
                "HCL_CONC": ["浓盐酸", "hcl"],
            },
            mesh_to_micron={"200": 75.0, "400": 38.0},
        )

    def test_byte_offset_multibyte_fullwidth(self) -> None:
        """Fullwidth digits, Greek micro, superscript, and CJK keep exact UTF-8 offsets."""
        raw = "０．４５μｍ² 混合纤维素酯 ２５㎜ 过滤阿西酮"
        res = self.svc.tokenize(raw)
        self.assertTrue(res.norm_info.had_fullwidth)
        self.assertTrue(res.norm_info.had_greek_micro)
        self.assertTrue(res.norm_info.had_superscript)
        self.assertIn(0.45, res.pore_um_values)
        self.assertIn(25.0, res.diameter_mm_values)
        self.assertEqual(res.polymers, ("MCE",))
        self.assertEqual(res.solvent_terms, ("ACETONE",))
        self.assertTrue(self.svc.verify_byte_alignment(raw, res.spans))
        raw_bytes = raw.encode("utf-8")
        for span in res.spans:
            self.assertEqual(
                raw_bytes[span.raw_byte_start:span.raw_byte_end].decode("utf-8"),
                raw[span.raw_char_start:span.raw_char_end],
            )

    def test_micro_sign_u00b5_and_greek_u03bc(self) -> None:
        """Both U+00B5 micro sign and U+03BC Greek mu map to micrometer values."""
        res_u00b5 = self.svc.tokenize("0.22\u00b5m PES 33mm")
        res_u03bc = self.svc.tokenize("0.22\u03bcm PES 33mm")
        self.assertEqual(res_u00b5.primary_pore_um(), 0.22)
        self.assertEqual(res_u03bc.primary_pore_um(), 0.22)
        self.assertTrue(res_u00b5.sterile_requested)
        self.assertEqual(res_u00b5.primary_diameter_mm(), 33.0)

    def test_scientific_exponent_and_nanometer_conversion(self) -> None:
        """Scientific notation 1.0x10^-7m and nanometer 220nm normalize to um."""
        res_sci = self.svc.tokenize("1.0×10⁻⁷m PTFE 13mm EtOAc")
        self.assertAlmostEqual(res_sci.primary_pore_um() or 0.0, 0.1, places=6)
        res_nm = self.svc.tokenize("220nm 聚醚砜 滤器")
        self.assertAlmostEqual(res_nm.primary_pore_um() or 0.0, 0.22, places=6)

    def test_mesh_to_micron_conversion(self) -> None:
        """Mesh notation 400目 converts to 38.0um and verifies byte offsets."""
        raw = "400目 聚丙烯 25mm 粗滤"
        res = self.svc.tokenize(raw)
        self.assertEqual(res.primary_pore_um(), 38.0)
        self.assertEqual(res.polymers, ("PP",))
        self.assertFalse(res.sterile_requested)
        self.assertTrue(self.svc.verify_byte_alignment(raw, res.spans))

    def test_empty_and_whitespace_guard(self) -> None:
        """Blank or control-only inputs return guarded empty result."""
        res = self.svc.tokenize("  \t\n ")
        self.assertTrue(res.is_empty_or_whitespace)
        self.assertEqual(res.spans, ())
        self.assertEqual(res.membrane_signal_score, 0.0)

    def test_non_membrane_consumable_low_signal(self) -> None:
        """Centrifuge tubes and pipette tips receive near-zero membrane signal score."""
        res = self.svc.tokenize("50ml 聚丙烯离心管 带刻度")
        self.assertFalse(res.is_empty_or_whitespace)
        self.assertLess(res.membrane_signal_score, 0.25)

    def test_mixed_pore_tandem_intent_keeps_text_order(self) -> None:
        """Mesh-before-micron tandem query: primary/secondary follow text, not scan order."""
        res = self.svc.tokenize("400目 预滤 后接 0.22μm 除菌过滤")
        # 目数先被提及, 即使词法先扫微米, 孔径序列也必须保持原文次序
        self.assertEqual(res.pore_um_values, (38.0, 0.22))
        intent = res.pore_intent
        self.assertEqual(intent.mode, "TANDEM")
        # 主孔径=最细终级(除菌), 副孔径=上游预滤, 主副不得颠倒
        self.assertEqual(intent.primary_pore_um, 0.22)
        self.assertEqual(intent.prefilter_pore_um_values, (38.0,))
        self.assertEqual(intent.alternate_pore_um_values, ())
        self.assertEqual(res.primary_pore_um(), 0.22)
        self.assertIn("预滤", intent.tandem_cues)

    def test_mixed_pore_compare_intent_marks_alternates(self) -> None:
        """Spec-comparison query keeps first mention primary and the rest as alternates."""
        res = self.svc.tokenize("0.45μm 还是 0.22μm 针头滤器")
        intent = res.pore_intent
        self.assertEqual(intent.mode, "COMPARE")
        self.assertEqual(intent.primary_pore_um, 0.45)
        self.assertEqual(intent.alternate_pore_um_values, (0.22,))
        # 比规格备选不得被当成串联必买预滤级
        self.assertEqual(intent.prefilter_pore_um_values, ())
        self.assertIn("还是", intent.compare_cues)

    def test_mixed_pore_ratio_fallback_without_cues(self) -> None:
        """No cue words: large tier gap implies tandem staging, adjacent tiers comparison."""
        res_tandem = self.svc.tokenize("400目 0.22μm 滤膜")
        self.assertEqual(res_tandem.pore_intent.mode, "TANDEM")
        self.assertEqual(res_tandem.pore_intent.primary_pore_um, 0.22)
        self.assertEqual(res_tandem.pore_intent.prefilter_pore_um_values, (38.0,))

        res_compare = self.svc.tokenize("0.45μm 0.22μm 滤膜")
        self.assertEqual(res_compare.pore_intent.mode, "COMPARE")
        self.assertEqual(res_compare.pore_intent.primary_pore_um, 0.45)
        self.assertEqual(res_compare.pore_intent.alternate_pore_um_values, (0.22,))

    def test_nanometer_before_micron_keeps_text_order(self) -> None:
        """Nanometer mention before micron mention must not be reordered by scan sequence."""
        res = self.svc.tokenize("220nm 预滤 0.45μm 精滤")
        self.assertEqual(res.pore_um_values, (0.22, 0.45))
        self.assertEqual(res.pore_intent.mode, "TANDEM")
        self.assertEqual(res.pore_intent.primary_pore_um, 0.22)
        self.assertEqual(res.pore_intent.prefilter_pore_um_values, (0.45,))


if __name__ == "__main__":
    unittest.main()
