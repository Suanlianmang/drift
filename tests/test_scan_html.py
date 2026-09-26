"""
tests/test_scan_html.py — analysis/scan.py: pure HTML -> ScanResult parsing,
plus its shingle() and structural_signature() helpers.

No DB, no file I/O — scan_html takes a string and returns a dataclass.
"""

import unittest

from drift.analysis.scan import scan_html, shingle, structural_signature


class ScanHtmlDataDriftTests(unittest.TestCase):
    def test_extracts_role_and_variant_from_data_drift_attribute(self):
        result = scan_html('<div data-drift="button/primary"></div>')
        self.assertEqual(len(result.elements), 1)
        occurrence = result.elements[0]
        self.assertEqual(occurrence.role, "button")
        self.assertEqual(occurrence.variant, "primary")
        self.assertEqual(occurrence.key, "button/primary")

    def test_multiple_occurrences_are_all_collected(self):
        html = '<div data-drift="a/one"></div><span data-drift="b/two"></span>'
        result = scan_html(html)
        self.assertEqual([e.key for e in result.elements], ["a/one", "b/two"])

    def test_data_drift_without_a_slash_is_ignored(self):
        # role/variant is required to have exactly the "/" separator form —
        # a bare identity with no variant must not become a phantom element.
        result = scan_html('<div data-drift="justarole"></div>')
        self.assertEqual(result.elements, [])

    def test_data_drift_with_empty_role_is_ignored(self):
        result = scan_html('<div data-drift="/onlyvariant"></div>')
        self.assertEqual(result.elements, [])

    def test_data_drift_with_empty_variant_is_ignored(self):
        result = scan_html('<div data-drift="onlyrole/"></div>')
        self.assertEqual(result.elements, [])

    def test_data_drift_role_and_variant_are_stripped_of_whitespace(self):
        result = scan_html('<div data-drift=" button / primary "></div>')
        self.assertEqual(result.elements[0].role, "button")
        self.assertEqual(result.elements[0].variant, "primary")

    def test_missing_data_drift_attribute_produces_no_elements(self):
        result = scan_html("<div class=\"button\"></div>")
        self.assertEqual(result.elements, [])


class ScanHtmlInlineOverrideTests(unittest.TestCase):
    def test_style_attribute_marks_inline_override(self):
        html = '<div data-drift="a/one" style="--color: red;"></div>'
        occurrence = scan_html(html).elements[0]
        self.assertTrue(occurrence.has_inline_override)
        self.assertEqual(occurrence.inline_style, "--color: red;")

    def test_no_style_attribute_means_no_override(self):
        html = '<div data-drift="a/one"></div>'
        occurrence = scan_html(html).elements[0]
        self.assertFalse(occurrence.has_inline_override)
        self.assertIsNone(occurrence.inline_style)

    def test_empty_style_attribute_means_no_override(self):
        html = '<div data-drift="a/one" style=""></div>'
        occurrence = scan_html(html).elements[0]
        self.assertFalse(occurrence.has_inline_override)
        self.assertIsNone(occurrence.inline_style)

    def test_whitespace_only_style_attribute_means_no_override(self):
        html = '<div data-drift="a/one" style="   "></div>'
        occurrence = scan_html(html).elements[0]
        self.assertFalse(occurrence.has_inline_override)
        self.assertIsNone(occurrence.inline_style)


class ScanHtmlComponentIncludeTests(unittest.TestCase):
    def test_drift_component_link_is_captured(self):
        html = '<link rel="drift-component" href="button.html">'
        result = scan_html(html)
        self.assertEqual(result.includes, ["button.html"])

    def test_rel_matching_is_case_insensitive(self):
        html = '<link rel="DRIFT-COMPONENT" href="button.html">'
        result = scan_html(html)
        self.assertEqual(result.includes, ["button.html"])

    def test_non_link_tag_with_matching_rel_is_ignored(self):
        # rel="drift-component" only means something on a <link> element.
        html = '<a rel="drift-component" href="button.html">not a real include</a>'
        result = scan_html(html)
        self.assertEqual(result.includes, [])

    def test_link_without_href_is_not_recorded(self):
        html = '<link rel="drift-component">'
        result = scan_html(html)
        self.assertEqual(result.includes, [])

    def test_unrelated_link_rel_is_ignored(self):
        html = '<link rel="stylesheet" href="site.css">'
        result = scan_html(html)
        self.assertEqual(result.includes, [])

    def test_multiple_includes_preserve_order(self):
        html = (
            '<link rel="drift-component" href="a.html">'
            '<link rel="drift-component" href="b.html">'
        )
        result = scan_html(html)
        self.assertEqual(result.includes, ["a.html", "b.html"])


class ScanHtmlStructureTests(unittest.TestCase):
    def test_tag_count_counts_every_start_tag(self):
        html = "<div><span></span><p></p></div>"
        result = scan_html(html)
        self.assertEqual(result.tag_count, 3)

    def test_text_tokens_are_whitespace_split_and_lowercased(self):
        html = "<p>Hello   World\nFoo</p>"
        result = scan_html(html)
        self.assertEqual(result.text_tokens, ["hello", "world", "foo"])

    def test_malformed_markup_does_not_raise(self):
        # html.parser degrades gracefully on unclosed/mismatched tags — the
        # scanner must never crash a scan pass over one bad file.
        html = "<div><span>unclosed<div data-drift=\"a/one\">"
        result = scan_html(html)
        self.assertEqual(result.elements[0].key, "a/one")

    def test_non_str_input_raises(self):
        with self.assertRaises(AssertionError):
            scan_html(None)

    def test_empty_string_produces_an_empty_result(self):
        result = scan_html("")
        self.assertEqual(result.elements, [])
        self.assertEqual(result.includes, [])
        self.assertEqual(result.tag_count, 0)
        self.assertEqual(result.text_tokens, [])


class ShingleTests(unittest.TestCase):
    def test_empty_token_list_returns_empty_set(self):
        self.assertEqual(shingle([]), set())

    def test_tokens_shorter_than_size_returns_one_shingle_of_everything(self):
        self.assertEqual(shingle(["a", "b"], size=5), {"a b"})

    def test_tokens_exactly_equal_to_size_returns_one_shingle(self):
        tokens = ["a", "b", "c"]
        self.assertEqual(shingle(tokens, size=3), {"a b c"})

    def test_tokens_one_more_than_size_returns_two_shingles(self):
        tokens = ["a", "b", "c", "d"]
        # windows: "a b c", "b c d"
        self.assertEqual(shingle(tokens, size=3), {"a b c", "b c d"})

    def test_size_must_be_positive(self):
        with self.assertRaises(AssertionError):
            shingle(["a"], size=0)

    def test_tokens_must_be_a_list(self):
        with self.assertRaises(AssertionError):
            shingle(("a", "b"))


class StructuralSignatureTests(unittest.TestCase):
    def test_signature_combines_tag_count_keys_and_includes(self):
        html = '<div data-drift="a/one"></div><link rel="drift-component" href="x.html">'
        result = scan_html(html)
        sig = structural_signature(result)
        self.assertEqual(sig, "2|a/one|x.html")

    def test_signature_is_stable_regardless_of_element_and_include_order(self):
        # Two documents that differ only in the order elements/includes
        # appear should be treated as structurally identical.
        html_a = (
            '<div data-drift="b/two"></div><div data-drift="a/one"></div>'
            '<link rel="drift-component" href="y.html">'
            '<link rel="drift-component" href="x.html">'
        )
        html_b = (
            '<div data-drift="a/one"></div><div data-drift="b/two"></div>'
            '<link rel="drift-component" href="x.html">'
            '<link rel="drift-component" href="y.html">'
        )
        self.assertEqual(
            structural_signature(scan_html(html_a)), structural_signature(scan_html(html_b))
        )

    def test_signature_of_empty_result(self):
        sig = structural_signature(scan_html(""))
        self.assertEqual(sig, "0||")


if __name__ == "__main__":
    unittest.main()
