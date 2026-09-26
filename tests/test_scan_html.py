"""
tests/test_scan_html.py — analysis/scan.py: pure HTML -> ScanResult parsing,
plus its shingle() and structural_signature() helpers.

No DB, no file I/O — scan_html takes a string and returns a dataclass.
"""

import unittest

from drift.analysis.scan import find_script_drift_keys, scan_html, shingle, structural_signature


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


class FindScriptDriftKeysTests(unittest.TestCase):
    """find_script_drift_keys(script): raw data-drift values inside one
    <script> body, across the three supported JS forms, in source order.
    This is the pure regex layer beneath scan_html's <script> handling —
    tested directly here so a regex regression is pinpointed without
    going through the HTMLParser plumbing.
    """

    def test_attr_in_string_double_quoted_html_with_escaped_quotes(self):
        # innerHTML-style: a JS string literal containing markup whose own
        # attribute quotes are escaped (\") because the JS string itself is
        # double-quoted.
        script = 'el.innerHTML = "<div data-drift=\\"card/one\\"></div>";'
        self.assertEqual(find_script_drift_keys(script), ["card/one"])

    def test_attr_in_string_template_literal(self):
        script = "el.innerHTML = `<div data-drift=\"input/default\"></div>`;"
        self.assertEqual(find_script_drift_keys(script), ["input/default"])

    def test_set_attribute_single_quoted_args(self):
        script = "el.setAttribute('data-drift', 'button/primary');"
        self.assertEqual(find_script_drift_keys(script), ["button/primary"])

    def test_set_attribute_double_quoted_args(self):
        script = 'el.setAttribute("data-drift", "surface/card");'
        self.assertEqual(find_script_drift_keys(script), ["surface/card"])

    def test_set_attribute_backtick_quoted_args(self):
        script = "el.setAttribute(`data-drift`, `nav/link`);"
        self.assertEqual(find_script_drift_keys(script), ["nav/link"])

    def test_dataset_drift_assignment(self):
        script = "el.dataset.drift = 'foo/bar';"
        self.assertEqual(find_script_drift_keys(script), ["foo/bar"])

    def test_interpolated_template_literal_value_is_skipped(self):
        # A "${...}" key can't be resolved statically — the plan's decision
        # is to drop it rather than guess, so only the literal form matches.
        script = 'el.setAttribute("data-drift", `role/${variant}`);'
        self.assertEqual(find_script_drift_keys(script), [])

    def test_value_without_a_slash_is_still_returned_unfiltered(self):
        # find_script_drift_keys does no key-shape validation (that's
        # _occurrence's job, downstream) — a bare "justarole" with no "/"
        # comes back as-is here.
        script = 'el.setAttribute("data-drift", "justarole");'
        self.assertEqual(find_script_drift_keys(script), ["justarole"])

    def test_identifier_ending_in_data_drift_is_not_matched(self):
        # (?<![\\w-]) lookbehind: "mydata-drift" has a word char ("y")
        # immediately before "data-drift" and must not match the
        # attr-in-string form.
        script = 'mydata-drift="a/b";'
        self.assertEqual(find_script_drift_keys(script), [])

    def test_source_order_is_preserved_across_all_three_forms(self):
        # One of each form, deliberately out of the order the three regexes
        # are checked in internally (dataset, setAttribute, attr-in-string)
        # — the returned order must follow match position in the text, not
        # which regex found it.
        script = (
            'el.dataset.drift = "z/last";\n'
            'el.setAttribute("data-drift","a/first");\n'
            'el.innerHTML = "<div data-drift=\\"m/mid\\"></div>";\n'
        )
        self.assertEqual(find_script_drift_keys(script), ["z/last", "a/first", "m/mid"])

    def test_no_data_drift_forms_present_returns_empty_list(self):
        self.assertEqual(find_script_drift_keys("console.log('hello');"), [])


class ScanHtmlScriptDriftTests(unittest.TestCase):
    """scan_html's <script>-body extraction: the HTMLParser plumbing around
    find_script_drift_keys (buffering handle_data chunks, flushing on
    </script>, and marking script-derived occurrences with in_script=True).
    """

    def test_set_attribute_in_script_produces_an_in_script_occurrence(self):
        html = '<script>el.setAttribute("data-drift", "surface/card");</script>'
        result = scan_html(html)
        self.assertEqual(len(result.elements), 1)
        occurrence = result.elements[0]
        self.assertEqual(occurrence.key, "surface/card")
        self.assertTrue(occurrence.in_script)

    def test_markup_occurrence_has_in_script_false(self):
        html = '<div data-drift="button/primary"></div>'
        occurrence = scan_html(html).elements[0]
        self.assertFalse(occurrence.in_script)

    def test_script_occurrence_never_has_an_inline_override(self):
        # Script-derived occurrences never parse a "style" from JS — style
        # is markup-only, per the plan's STEP 2 decisions.
        html = '<script>el.setAttribute("data-drift", "surface/card");</script>'
        occurrence = scan_html(html).elements[0]
        self.assertFalse(occurrence.has_inline_override)
        self.assertIsNone(occurrence.inline_style)

    def test_script_value_without_a_slash_produces_no_occurrence(self):
        # Unlike find_script_drift_keys (which returns it raw), scan_html
        # routes the value through the same _occurrence() gate as markup,
        # so a slash-less key is dropped here.
        html = '<script>el.setAttribute("data-drift", "justarole");</script>'
        self.assertEqual(scan_html(html).elements, [])

    def test_interpolated_key_in_script_produces_no_occurrence(self):
        html = '<script>el.setAttribute("data-drift", `role/${v}`);</script>'
        self.assertEqual(scan_html(html).elements, [])

    def test_markup_and_script_same_key_both_recorded_markup_first(self):
        # Same identity declared twice — once in markup, once re-applied via
        # JS. Both must be kept (run_scan's caller dedupes usage rows itself
        # via INSERT OR IGNORE), in source order, each carrying its own
        # correct in_script flag.
        html = (
            '<div data-drift="button/primary"></div>'
            '<script>el.setAttribute("data-drift","button/primary");</script>'
        )
        result = scan_html(html)
        self.assertEqual([(e.key, e.in_script) for e in result.elements],
                         [("button/primary", False), ("button/primary", True)])

    def test_closing_div_tag_literal_inside_a_js_string_does_not_confuse_the_parser(self):
        # A JS string containing the literal text "</div>" must not be
        # mistaken for real markup closing early, and must not interfere
        # with correctly identifying what's script vs. what's markup that
        # follows the script block.
        html = (
            '<script>var s = "</div>"; el.setAttribute("data-drift", "x/one");</script>'
            '<div data-drift="after/markup"></div>'
        )
        result = scan_html(html)
        self.assertEqual([(e.key, e.in_script) for e in result.elements],
                         [("x/one", True), ("after/markup", False)])

    def test_data_drift_text_inside_a_style_tag_is_not_extracted(self):
        # <style> is not <script> — _script_chunks is only opened for
        # tag == "script", so text inside a <style> block (even one that
        # happens to spell "data-drift=...") is never scanned for keys.
        html = '<style>/* data-drift="z/z" */</style>'
        self.assertEqual(scan_html(html).elements, [])

    def test_data_drift_text_inside_an_html_comment_is_not_extracted(self):
        # HTMLParser delivers comment bodies via handle_comment, never
        # handle_data, so a data-drift-shaped string sitting in an HTML
        # comment (outside any script) is never buffered or scanned.
        html = '<!-- data-drift="z/z" -->'
        self.assertEqual(scan_html(html).elements, [])

    def test_multiple_script_blocks_are_each_flushed_independently(self):
        # _flush_script() must reset _script_chunks to None after each
        # </script>, so a second <script> block starts its own fresh buffer
        # rather than accumulating onto (or being confused by) the first.
        html = (
            '<script>el.setAttribute("data-drift","a/one");</script>'
            '<script>el.setAttribute("data-drift","b/two");</script>'
        )
        result = scan_html(html)
        self.assertEqual([e.key for e in result.elements], ["a/one", "b/two"])

    def test_unterminated_script_tag_still_recovers_its_keys(self):
        # Python's HTMLParser buffers <script> content internally waiting
        # for a matching </script> and never delivers it via handle_data at
        # all when that close tag never arrives — the raw text is left
        # sitting in parser.rawdata even after close(). scan_html pulls
        # rawdata into the script buffer before its final flush specifically
        # to recover this case, so an unterminated <script> must still
        # surface its data-drift keys rather than silently losing them.
        html = '<script>el.setAttribute("data-drift","x/one");'
        result = scan_html(html)
        self.assertEqual([e.key for e in result.elements], ["x/one"])
        self.assertTrue(result.elements[0].in_script)

    def test_unterminated_script_still_filters_interpolated_keys(self):
        # The rawdata-recovery path feeds through the same
        # find_script_drift_keys/_occurrence pipeline as a normally-closed
        # script, so a "${...}" key is dropped here too.
        html = '<script>el.setAttribute("data-drift", `role/${v}`);'
        self.assertEqual(scan_html(html).elements, [])

    def test_normally_closed_script_is_not_double_counted_via_rawdata(self):
        # Regression guard for the rawdata-recovery line added for the
        # unterminated case above: on a NORMALLY closed <script>, rawdata is
        # already empty by the time scan_html reaches it (handle_endtag's
        # _flush_script already ran and reset _script_chunks to None), so
        # appending rawdata must be a true no-op — the key must be counted
        # exactly once, not twice.
        html = '<script>el.setAttribute("data-drift","x/one");</script>'
        result = scan_html(html)
        self.assertEqual([e.key for e in result.elements], ["x/one"])

    def test_attribute_selector_string_in_script_is_not_extracted(self):
        # A data-drift value built as a CSS attribute-selector string, e.g.
        # for querySelectorAll('[data-drift="role/variant"]'), is reading an
        # existing selector, not declaring a new identity — the
        # attr-in-string regex must skip it (only this form; setAttribute/
        # dataset.drift forms have no such exclusion since they can't appear
        # inside a selector string).
        script = 'document.querySelectorAll(\'[data-drift="button/primary"]\');'
        self.assertEqual(find_script_drift_keys(script), [])

    def test_attribute_selector_exclusion_tolerates_whitespace_before_bracket(self):
        script = 'document.querySelectorAll(\'[ data-drift="button/primary" ]\');'
        self.assertEqual(find_script_drift_keys(script), [])

    def test_attribute_in_string_not_preceded_by_a_bracket_still_matches(self):
        # The exclusion is specific to the "[" immediately before the
        # data-drift text (skipping whitespace) — an ordinary markup string
        # must not be swept up by an overly broad version of this check.
        script = 'el.innerHTML = "<div data-drift=\\"card/one\\"></div>";'
        self.assertEqual(find_script_drift_keys(script), ["card/one"])

    def test_attribute_selector_with_trailing_css_rule_text_is_still_excluded(self):
        # A full selector-plus-rule string (e.g. built for a textContent
        # <style> injection) — the "[" check only needs to look backward
        # from the match, so trailing text after the closing "]" is
        # irrelevant to the exclusion.
        script = "el.textContent = '[data-drift=\"k/v\"] {color:red}';"
        self.assertEqual(find_script_drift_keys(script), [])

    def test_data_drift_inside_a_js_line_comment_is_still_scanned_known_limitation(self):
        # Documented known limitation (find_script_drift_keys docstring):
        # unlike the attribute-selector-bracket exclusion above, a
        # data-drift string sitting inside a "//" line comment is NOT
        # excluded — it is scanned as if it were live code. This test pins
        # today's actual (not ideal) behavior so a future change to it is a
        # deliberate decision, not an accident.
        script = (
            'function f(){\n'
            '  // data-drift="cmt/one" is old, unused now\n'
            '  el.setAttribute("data-drift","a/one");\n'
            '}'
        )
        self.assertEqual(find_script_drift_keys(script), ["cmt/one", "a/one"])

    def test_text_tokens_still_collected_from_script_body(self):
        # handle_data's existing text_tokens behavior (unchanged by this
        # feature) must still run for script bodies, since handle_data is
        # shared code that both buffers script chunks and tokenizes text.
        html = '<script>el.setAttribute("data-drift","a/one");</script>'
        result = scan_html(html)
        self.assertIn('el.setattribute("data-drift","a/one");', result.text_tokens)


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
