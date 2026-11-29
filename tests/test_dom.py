"""
tests/test_dom.py — drift/analysis/dom.py: parse_dom(text) -> Dom.

Pure str -> Dom, no file or DB I/O, so these are direct unittest.TestCase
tests over literal HTML fixtures. Ground truth for every assertion here was
checked by actually running parse_dom against the snippet (not hand-derived)
before being pinned into an assertion.
"""

import unittest

from drift.analysis.dom import UNKNOWN_PARENT, parse_dom


class NestingAndParentIndexTests(unittest.TestCase):
    """Basic tree shape: parent is an index into Dom.nodes, document-top
    elements have parent=None, and nested elements chain correctly."""

    def test_top_level_element_has_parent_none(self):
        dom = parse_dom('<div data-drift="a/b"></div>')
        self.assertEqual(len(dom.nodes), 1)
        self.assertIsNone(dom.nodes[0].parent)

    def test_nested_elements_point_at_their_immediate_parent_index(self):
        dom = parse_dom('<div id="outer"><span id="inner"><b id="deep"></b></span></div>')
        outer, inner, deep = dom.nodes
        self.assertIsNone(outer.parent)
        self.assertEqual(inner.parent, 0)
        self.assertEqual(deep.parent, 1)

    def test_siblings_share_the_same_parent_index(self):
        dom = parse_dom('<div id="p"><span id="a"></span><span id="b"></span></div>')
        parent, a, b = dom.nodes
        self.assertEqual(a.parent, 0)
        self.assertEqual(b.parent, 0)


class VoidAndSelfClosingTagTests(unittest.TestCase):
    """Void tags (input, br, img, ...) and explicitly self-closed tags never
    push onto the open-element stack — a following sibling must NOT be
    mis-parented as their child."""

    def test_void_tag_does_not_become_parent_of_its_following_sibling(self):
        dom = parse_dom('<div data-drift="a/b"><input><button data-drift="c/d">x</button></div>')
        div, inp, button = dom.nodes
        self.assertEqual(inp.parent, 0)     # input is div's child
        self.assertEqual(button.parent, 0)  # button is ALSO div's child, not input's
        self.assertNotEqual(button.parent, 1)

    def test_self_closing_custom_tag_does_not_become_parent_of_next_sibling(self):
        dom = parse_dom('<div data-drift="a/b"><my-el/><span data-drift="c/d">x</span></div>')
        div, my_el, span = dom.nodes
        self.assertEqual(my_el.parent, 0)
        self.assertEqual(span.parent, 0)

    def test_every_documented_void_tag_skips_the_stack(self):
        # One representative check per void tag name from the module's
        # _VOID_TAGS set — each must leave its sibling parented at the
        # enclosing element, not at the void tag itself.
        for tag in ("area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"):
            html = f'<div id="wrap"><{tag}><span id="sib"></span></div>'
            dom = parse_dom(html)
            sib = dom.nodes[-1]
            self.assertEqual(sib.tag, "span")
            self.assertEqual(sib.parent, 0, f"{tag} must not push onto the stack")


class StrayAndUnclosedTagTests(unittest.TestCase):
    """handle_endtag pops to the nearest matching open ancestor; an end tag
    with no matching open ancestor anywhere on the stack is simply ignored
    (not an error, not a node)."""

    def test_stray_end_tag_with_no_matching_open_ancestor_is_ignored(self):
        dom = parse_dom('<div data-drift="a/b">text</span><span data-drift="c/d">y</span></div>')
        # The stray </span> must not close the outer <div> early or create
        # any phantom node — exactly two real elements exist.
        self.assertEqual(len(dom.nodes), 2)
        div, span = dom.nodes
        self.assertEqual(span.parent, 0)

    def test_unclosed_p_is_implicitly_closed_by_a_later_p(self):
        # HTMLParser itself has no optional-end-tag rules; dom.py's
        # _AUTO_CLOSE table applies HTML5's: a new <p> closes an open <p>,
        # so the two are SIBLINGS (what a browser builds), not nested.
        dom = parse_dom('<p data-drift="a/b">one<p data-drift="c/d">two</p>tail')
        self.assertEqual(len(dom.nodes), 2)
        first, second = dom.nodes
        self.assertIsNone(first.parent)
        self.assertIsNone(second.parent)
        chain_second, complete_second = dom.chain(1)
        self.assertEqual(chain_second, ("c/d",))
        self.assertTrue(complete_second)

    def test_unclosed_p_is_implicitly_closed_by_a_block_element(self):
        dom = parse_dom('<p id="a">x<div id="b">y</div>')
        p, div = dom.nodes
        self.assertIsNone(div.parent)

    def test_unclosed_li_is_implicitly_closed_by_the_next_li(self):
        dom = parse_dom('<ul id="u"><li id="a">a<li id="b">b</ul><div id="after"></div>')
        ul, a, b, after = dom.nodes
        self.assertEqual(a.parent, 0)
        self.assertEqual(b.parent, 0)
        self.assertIsNone(after.parent)

    def test_new_tr_closes_both_an_open_td_and_its_tr(self):
        dom = parse_dom('<table id="t"><tr id="r1"><td id="c1">x<tr id="r2"><td id="c2">y</table>')
        table, r1, c1, r2, c2 = dom.nodes
        self.assertEqual(r1.parent, 0)
        self.assertEqual(c1.parent, 1)
        self.assertEqual(r2.parent, 0)
        self.assertEqual(c2.parent, 3)


class AutoCloseScopeTests(unittest.TestCase):
    """Implicit end tags search down the open stack (closing inline elements
    above the match) but stop at scope boundaries."""

    def test_block_start_closes_p_across_open_inline_elements(self):
        dom = parse_dom('<p id="p"><span id="s">x<div id="d">y</div>')
        p, span, div = dom.nodes
        self.assertIsNone(div.parent)

    def test_li_start_closes_li_across_open_inline_elements(self):
        dom = parse_dom('<ul id="u"><li id="a"><span id="s">a<li id="b">b</ul>')
        ul, a, span, b = dom.nodes
        self.assertEqual(a.parent, 0)
        self.assertEqual(b.parent, 0)

    def test_nested_list_does_not_close_outer_li(self):
        dom = parse_dom('<ul id="u1"><li id="a">a<ul id="u2"><li id="b">b</ul></ul>')
        u1, a, u2, b = dom.nodes
        self.assertEqual(u2.parent, 1)
        self.assertEqual(b.parent, 2)

    def test_p_inside_button_is_not_closed_by_outer_p(self):
        dom = parse_dom('<p id="o"><button id="b"><p id="i">x</button>')
        outer, button, inner = dom.nodes
        self.assertEqual(button.parent, 0)
        self.assertEqual(inner.parent, 1)

    def test_div_inside_td_does_not_close_p_outside_table(self):
        dom = parse_dom('<p id="o"><table id="t"><tr><td id="c"><div id="d">x</div></td></tr></table>')
        o, t, tr, c, d = dom.nodes
        self.assertEqual(d.parent, 3)

    def test_td_closes_open_cell_across_inline_elements(self):
        dom = parse_dom('<table id="t"><tr id="r"><td id="c1"><b id="b">x<td id="c2">y</table>')
        t, r, c1, b, c2 = dom.nodes
        self.assertEqual(c2.parent, 1)

    def test_td_does_not_close_cell_of_outer_table(self):
        dom = parse_dom('<table id="t1"><tr><td id="c1"><table id="t2"><tr><td id="c2">x</table></table>')
        t1, r1, c1, t2, r2, c2 = dom.nodes
        self.assertEqual(t2.parent, 2)
        self.assertEqual(c2.parent, 4)

    def test_tbody_closes_open_cell_row_and_section(self):
        dom = parse_dom('<table id="t"><tbody id="b1"><tr id="r"><td id="c">x<tbody id="b2">')
        t, b1, r, c, b2 = dom.nodes
        self.assertEqual(b2.parent, 0)


class DriftKeyValidityTests(unittest.TestCase):
    """drift_key is only set for "role/variant" with BOTH halves non-empty
    and no "${" (an unresolved template-literal interpolation)."""

    def test_well_formed_role_slash_variant_is_a_valid_key(self):
        node = parse_dom('<div data-drift="role/variant"></div>').nodes[0]
        self.assertEqual(node.drift_key, "role/variant")

    def test_missing_variant_half_is_invalid(self):
        node = parse_dom('<div data-drift="role/"></div>').nodes[0]
        self.assertIsNone(node.drift_key)

    def test_missing_role_half_is_invalid(self):
        node = parse_dom('<div data-drift="/variant"></div>').nodes[0]
        self.assertIsNone(node.drift_key)

    def test_no_slash_at_all_is_invalid(self):
        node = parse_dom('<div data-drift="role"></div>').nodes[0]
        self.assertIsNone(node.drift_key)

    def test_empty_value_is_invalid(self):
        node = parse_dom('<div data-drift=""></div>').nodes[0]
        self.assertIsNone(node.drift_key)

    def test_no_data_drift_attr_at_all_is_none(self):
        node = parse_dom("<div></div>").nodes[0]
        self.assertIsNone(node.drift_key)

    def test_unresolved_template_literal_interpolation_is_invalid(self):
        node = parse_dom('<div data-drift="role/${x}"></div>').nodes[0]
        self.assertIsNone(node.drift_key)

    def test_extra_slash_in_variant_half_is_kept_verbatim(self):
        # partition() splits on the FIRST "/" only — "a/b/c" round-trips
        # as role="a", variant="b/c", rejoined to the same literal string.
        node = parse_dom('<div data-drift="a/b/c"></div>').nodes[0]
        self.assertEqual(node.drift_key, "a/b/c")

    def test_whitespace_only_halves_are_invalid(self):
        node = parse_dom('<div data-drift="  /  "></div>').nodes[0]
        self.assertIsNone(node.drift_key)


class StyleSpanTests(unittest.TestCase):
    """style_span points at the style="" attribute's VALUE in the ORIGINAL
    (undecoded) text — exact offsets matter for node_for_style_offset."""

    def test_style_span_covers_exactly_the_attribute_value(self):
        text = '<div style="color:red" data-drift="a/b"></div>'
        node = parse_dom(text).nodes[0]
        self.assertIsNotNone(node.style_span)
        start, end = node.style_span
        self.assertEqual(text[start:end], "color:red")

    def test_style_span_offsets_point_into_original_text_even_after_an_html_entity(self):
        # &amp; inside the style value must not throw off offset math: the
        # span is computed from the RAW starttag text (HTMLParser's
        # get_starttag_text), not the entity-decoded value.
        text = "<div style=\"content: '&amp;'; color: red\" data-drift=\"a/b\">x</div>"
        node = parse_dom(text).nodes[0]
        start, end = node.style_span
        self.assertEqual(text[start:end], "content: '&amp;'; color: red")

    def test_no_style_attribute_means_style_span_is_none(self):
        node = parse_dom('<div data-drift="a/b"></div>').nodes[0]
        self.assertIsNone(node.style_span)

    def test_node_for_style_offset_finds_the_owning_node(self):
        text = '<div style="color:red"></div><span style="color:blue"></span>'
        dom = parse_dom(text)
        red_start = text.index("color:red")
        blue_start = text.index("color:blue")
        self.assertEqual(dom.node_for_style_offset(red_start), 0)
        self.assertEqual(dom.node_for_style_offset(blue_start), 1)

    def test_node_for_style_offset_outside_any_style_span_is_none(self):
        text = '<div style="color:red"></div>'
        dom = parse_dom(text)
        self.assertIsNone(dom.node_for_style_offset(0))  # points at "<div", not the style value

    def test_node_for_style_offset_rejects_negative_offset(self):
        dom = parse_dom("<div></div>")
        with self.assertRaises(AssertionError):
            dom.node_for_style_offset(-1)


class ScriptFragmentTests(unittest.TestCase):
    """Markup strings built in <script> bodies get their own detached
    fragment(s): root nodes parent at UNKNOWN_PARENT (a real DOM parent
    exists but can't be known statically)."""

    def test_script_built_root_element_parents_at_unknown_parent(self):
        html = '<script>el.innerHTML = \'<div data-drift="a/b"></div>\';</script>'
        dom = parse_dom(html)
        script_nodes = [n for n in dom.nodes if n.origin == "script"]
        self.assertEqual(len(script_nodes), 1)
        self.assertEqual(script_nodes[0].parent, UNKNOWN_PARENT)

    def test_chain_from_a_script_root_is_incomplete(self):
        html = '<script>el.innerHTML = \'<div data-drift="a/b"></div>\';</script>'
        dom = parse_dom(html)
        index = next(i for i, n in enumerate(dom.nodes) if n.origin == "script")
        chain, complete = dom.chain(index)
        self.assertEqual(chain, ("a/b",))
        self.assertFalse(complete)

    def test_double_quoted_attrs_inside_a_single_quoted_js_string_are_unescaped(self):
        # \" must be unescaped to " before the tag tokenizer runs, so
        # data-drift="x/y" (escaped because the JS string itself uses
        # double quotes) is still recognized.
        html = '<script>el.innerHTML = "<div data-drift=\\"x/y\\"></div>";</script>'
        dom = parse_dom(html)
        script_nodes = [n for n in dom.nodes if n.origin == "script"]
        self.assertEqual(len(script_nodes), 1)
        self.assertEqual(script_nodes[0].drift_key, "x/y")

    def test_js_less_than_comparison_creates_no_node(self):
        # `a < b` / `i < n` must not be mistaken for the start of a tag —
        # the character after "<" is a space/identifier-with-space, which
        # the tag-token regex's grammar should reject.
        html = "<script>let a = 1, b = 2; if (a < b) { console.log('ok'); }</script>"
        dom = parse_dom(html)
        script_nodes = [n for n in dom.nodes if n.origin == "script"]
        self.assertEqual(script_nodes, [])

    def test_js_loop_counter_comparison_creates_no_node(self):
        html = "<script>for (let i = 0; i<n; i++) {}</script>"
        dom = parse_dom(html)
        script_nodes = [n for n in dom.nodes if n.origin == "script"]
        self.assertEqual(script_nodes, [])

    def test_nested_template_literal_from_todo_columns_add_row(self):
        # Real-world shape pulled from tests/fixtures/todo/todo-columns.html's
        # render(): a template literal containing a ${cond ? `<nested
        # template>` : ''} branch. The tag tokenizer is unaware of JS/string
        # structure, so it just picks up every tag-shaped token in source
        # order across the whole script body.
        html = """<script>
          col.innerHTML = `
            <div class="col-header">
              <span class="count" data-drift="badge/count">${items.length}</span>
            </div>
            ${g.addable ? `
            <div class="add-row">
              <input type="text" data-drift="input/default">
              <button data-drift="button/primary">Add</button>
            </div>` : ''}
          `;
        </script>"""
        dom = parse_dom(html)
        script_tags = [n.tag for n in dom.nodes if n.origin == "script"]
        self.assertEqual(script_tags, ["div", "span", "div", "input", "button"])

    def test_script_keys_include_setattribute_and_dataset_forms(self):
        html = (
            "<script>"
            'el.setAttribute("data-drift", "surface/card");'
            'other.dataset.drift = "badge/count";'
            "</script>"
        )
        dom = parse_dom(html)
        self.assertEqual(set(dom.script_keys), {"surface/card", "badge/count"})

    def test_script_keys_deduped_and_in_source_order(self):
        html = (
            "<script>"
            'el.setAttribute("data-drift", "a/b");'
            'el2.setAttribute("data-drift", "c/d");'
            'el3.setAttribute("data-drift", "a/b");'
            "</script>"
        )
        dom = parse_dom(html)
        self.assertEqual(dom.script_keys, ("a/b", "c/d"))

    def test_known_classes_union_markup_and_script_nodes(self):
        html = (
            '<div class="markup-cls"></div>'
            '<script>el.innerHTML = \'<span class="script-cls"></span>\';</script>'
        )
        dom = parse_dom(html)
        self.assertEqual(dom.known_classes, frozenset({"markup-cls", "script-cls"}))


class VoidTagInScriptFragmentBugTests(unittest.TestCase):
    """REGRESSION: _parse_script_fragment's void-tag check used to be inverted
    relative to the markup parser's (_MarkupParser._add_node), both now share
    _pushes_onto_stack's rule: push iff `tag not in _VOID_TAGS and not self_closing`.

    Previously, a void tag with NO trailing "/>" (the common, valid HTML
    form, e.g. plain "<input>") fell through and got PUSHED onto the stack,
    becoming the (wrong) parent of every following sibling until a
    same-named end tag (which a void element never has) — in practice it
    never popped again.

    This was found by running the real tests/fixtures/todo/todo-columns.html
    fixture through parse_dom: its script-built <input data-drift=
    "input/default"> (no self-closing slash) incorrectly became the parent
    of the <button data-drift="button/primary"> that follows it, when both
    are actually siblings under the same <div class="add-row">. The
    assertion below reproduces it with a minimal synthetic fragment.
    """

    def test_void_tag_in_script_markup_must_not_become_parent_of_its_sibling(self):
        html = (
            "<script>el.innerHTML = '"
            '<div data-drift="surface/card">'
            '<input data-drift="input/default">'
            '<button data-drift="button/primary">Add</button>'
            "</div>"
            "';</script>"
        )
        dom = parse_dom(html)
        input_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "input")
        button_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "button")
        div_index = next(i for i, n in enumerate(dom.nodes) if n.tag == "div")

        # Correct behavior: input is a void tag, so it must never be pushed;
        # button's parent must be the enclosing div, not the input.
        self.assertEqual(dom.nodes[button_index].parent, div_index)
        self.assertNotEqual(dom.nodes[button_index].parent, input_index)

        # And button's governing chain should be exactly its own key plus
        # its real ancestor's — never a spurious extra link through input.
        chain, _complete = dom.chain(button_index)
        self.assertEqual(chain, ("button/primary", "surface/card"))


class ChainTests(unittest.TestCase):
    """Dom.chain(i): drift keys from node i up to the document root,
    nearest-first; complete=False iff the walk hit UNKNOWN_PARENT."""

    def test_chain_is_empty_tuple_when_no_ancestor_or_self_is_tagged(self):
        dom = parse_dom('<div><span id="s"></span></div>')
        chain, complete = dom.chain(1)
        self.assertEqual(chain, ())
        self.assertTrue(complete)  # reached real document root (markup parent=None)

    def test_chain_includes_self_before_ancestors_nearest_first(self):
        dom = parse_dom('<div data-drift="a/b"><span data-drift="c/d" id="s"></span></div>')
        chain, complete = dom.chain(1)
        self.assertEqual(chain, ("c/d", "a/b"))
        self.assertTrue(complete)

    def test_chain_skips_untagged_intermediate_ancestors(self):
        dom = parse_dom(
            '<div data-drift="a/b"><div class="untagged"><span data-drift="c/d" id="s"></span></div></div>'
        )
        chain, complete = dom.chain(2)
        self.assertEqual(chain, ("c/d", "a/b"))

    def test_chain_rejects_an_out_of_range_index(self):
        dom = parse_dom("<div></div>")
        with self.assertRaises(AssertionError):
            dom.chain(5)
        with self.assertRaises(AssertionError):
            dom.chain(-1)


class DescribeTests(unittest.TestCase):
    """Dom.describe(i): "tag#id.class1.class2" (tag, then #id, then the
    first two classes SORTED — frozenset carries no source order)."""

    def test_describe_includes_tag_id_and_classes(self):
        dom = parse_dom('<button id="save" class="primary cta"></button>')
        self.assertEqual(dom.describe(0), "button#save.cta.primary")  # classes sorted alphabetically

    def test_describe_with_only_a_tag(self):
        dom = parse_dom("<div></div>")
        self.assertEqual(dom.describe(0), "div")

    def test_describe_caps_at_two_classes(self):
        dom = parse_dom('<div class="a b c d"></div>')
        self.assertEqual(dom.describe(0), "div.a.b")

    def test_describe_rejects_out_of_range_index(self):
        dom = parse_dom("<div></div>")
        with self.assertRaises(AssertionError):
            dom.describe(1)


if __name__ == "__main__":
    unittest.main()
