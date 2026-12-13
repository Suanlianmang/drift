"""
tests/test_inspect_rules.py — pure rule tests for drift.analysis.inspect.

No browser, no I/O: every test builds PageFacts / ElementFacts by hand and
asserts what find_issues() / rows() return. Source of truth is
docs/notes/inspect-spec.md. Each check is exercised on both sides of its
threshold so an off-by-one (< vs <=, +1 px tolerance, 600 vs 601) fails.
"""

import unittest

from drift.analysis import inspect as ins
from drift.analysis.inspect import (
    Box,
    ElementFacts,
    ElementRow,
    FailedRequest,
    InspectIssue,
    PageFacts,
    find_issues,
    rows,
)

# --- factories -------------------------------------------------------------
# Defaults describe a quiet element: no overflow, black on white, no text, not
# tappable. Each element gets its own y band (index * 100) so two default
# elements never intersect by accident; overlap tests override box explicitly.


def el(index=0, **over):
    fields = dict(
        index=index,
        parent=None,
        path=f"div.e{index}",
        key=None,
        text="",
        box=Box(x=0.0, y=float(index * 100), w=100.0, h=20.0),
        scroll_w=100,
        client_w=100,
        scroll_h=20,
        client_h=20,
        overflow_x="visible",
        overflow_y="visible",
        text_overflow="clip",
        position="static",
        color="rgb(0, 0, 0)",
        background="rgb(255, 255, 255)",
        font_size_px=16.0,
        font_weight=400,
        tappable=False,
        row=False,
        styles={},
    )
    fields.update(over)
    return ElementFacts(**fields)


def page(elements=(), **over):
    fields = dict(
        width=1280,
        height=800,
        page_scroll_width=1280,
        elements=tuple(elements),
        truncated=False,
        unmatched=(),
        console=(),
        failed=(),
    )
    fields.update(over)
    return PageFacts(**fields)


def checks(issues):
    return [i.check for i in issues]


def only(issues, check):
    return [i for i in issues if i.check == check]


class Constants(unittest.TestCase):
    # Locks the public thresholds so a silent change shows up here.
    def test_constants(self):
        self.assertEqual(
            ins.CHECKS,
            ("page-scroll", "overflow", "clipped", "overlap", "tap-target", "contrast", "console", "request"),
        )
        self.assertEqual(ins.MOBILE_WIDTH_MAX, 600)
        self.assertEqual(ins.TAP_MIN_PX, 44)
        self.assertEqual(ins.ELEMENTS_MAX, 2000)
        self.assertEqual(
            ins.STYLE_PROPS,
            ("display", "font-size", "font-weight", "line-height", "color",
             "background-color", "padding", "margin", "gap", "border-radius"),
        )


class EmptyAndClean(unittest.TestCase):
    def test_empty_page_has_no_issues_and_no_rows(self):
        facts = page()
        self.assertEqual(find_issues(facts), [])
        self.assertEqual(rows(facts), [])

    def test_quiet_element_has_no_issues(self):
        self.assertEqual(find_issues(page([el(0, text="hello")])), [])

    def test_find_issues_is_deterministic_and_does_not_mutate(self):
        facts = page([el(0, scroll_w=500)], console=("boom",))
        self.assertEqual(find_issues(facts), find_issues(facts))


class PageScroll(unittest.TestCase):
    # Tolerance: page_scroll_width > width + 1. Equal and +1 are fine; +2 is not.
    def test_within_tolerance_no_issue(self):
        self.assertEqual(find_issues(page(width=375, page_scroll_width=375)), [])
        self.assertEqual(find_issues(page(width=375, page_scroll_width=376)), [])

    def test_beyond_tolerance_one_document_issue(self):
        issues = find_issues(page(width=375, page_scroll_width=377))
        self.assertEqual(checks(issues), ["page-scroll"])
        self.assertEqual(issues[0].path, "document")
        self.assertIsNone(issues[0].key)
        self.assertTrue(issues[0].message)

    def test_narrower_page_scroll_is_fine(self):
        self.assertEqual(find_issues(page(width=375, page_scroll_width=300)), [])


class Overflow(unittest.TestCase):
    def test_x_within_tolerance_none_beyond_flagged(self):
        self.assertEqual(find_issues(page([el(0, scroll_w=101)])), [])
        issues = find_issues(page([el(0, path="div.box", key="k", scroll_w=102)]))
        self.assertEqual(checks(issues), ["overflow"])
        self.assertEqual((issues[0].path, issues[0].key), ("div.box", "k"))

    def test_y_within_tolerance_none_beyond_flagged(self):
        self.assertEqual(find_issues(page([el(0, scroll_h=21)])), [])
        self.assertEqual(checks(find_issues(page([el(0, scroll_h=22)]))), ["overflow"])

    def test_hidden_or_clip_axis_is_clipped_not_overflow(self):
        for value in ("hidden", "clip"):
            with self.subTest(overflow_x=value):
                issues = find_issues(page([el(0, scroll_w=300, overflow_x=value)]))
                self.assertEqual(checks(issues), ["clipped"])
            with self.subTest(overflow_y=value):
                issues = find_issues(page([el(0, scroll_h=300, overflow_y=value)]))
                self.assertEqual(checks(issues), ["clipped"])

    def test_scroll_and_auto_are_neither(self):
        for value in ("scroll", "auto"):
            with self.subTest(value=value):
                self.assertEqual(find_issues(page([el(0, scroll_w=300, overflow_x=value)])), [])
                self.assertEqual(find_issues(page([el(0, scroll_h=300, overflow_y=value)])), [])

    def test_axis_specific_overflow_value(self):
        # x is hidden but only y spills: y's overflow is visible -> overflow, not clipped.
        issues = find_issues(page([el(0, scroll_h=300, overflow_x="hidden", overflow_y="visible")]))
        self.assertEqual(checks(issues), ["overflow"])
        # x spills while only y is hidden -> overflow (x is visible).
        issues = find_issues(page([el(0, scroll_w=300, overflow_x="visible", overflow_y="hidden")]))
        self.assertEqual(checks(issues), ["overflow"])

    def test_zero_client_width_skips_overflow(self):
        self.assertEqual(find_issues(page([el(0, client_w=0, scroll_w=50, scroll_h=300)])), [])

    def test_only_deepest_offender_is_flagged(self):
        # body > main > card > p all spill on x because p does: one issue, on p.
        chain = [
            el(0, path="body", box=Box(0.0, 0.0, 100.0, 20.0), scroll_w=300),
            el(1, parent=0, path="main", box=Box(0.0, 100.0, 100.0, 20.0), scroll_w=300),
            el(2, parent=1, path="div.card", box=Box(0.0, 200.0, 100.0, 20.0), scroll_w=300),
            el(3, parent=2, path="p", box=Box(0.0, 300.0, 100.0, 20.0), scroll_w=300),
        ]
        issues = find_issues(page(chain))
        self.assertEqual([(i.check, i.path) for i in issues], [("overflow", "p")])

    def test_sibling_on_other_axis_gets_own_issue_and_parent_stays_skipped(self):
        els = [
            el(0, path="div.card", box=Box(0.0, 0.0, 100.0, 20.0), scroll_w=300, scroll_h=300),
            el(1, parent=0, path="p", box=Box(0.0, 100.0, 100.0, 20.0), scroll_w=300),
            el(2, parent=0, path="div.tall", box=Box(0.0, 200.0, 100.0, 20.0), scroll_h=300),
        ]
        issues = find_issues(page(els))
        self.assertEqual([(i.check, i.path) for i in issues], [("overflow", "p"), ("overflow", "div.tall")])

    def test_ancestor_with_own_y_spill_only_skipped_on_x(self):
        # Parent spills y by itself, child spills x: different axes, both reported.
        els = [
            el(0, path="div.card", box=Box(0.0, 0.0, 100.0, 20.0), scroll_h=300),
            el(1, parent=0, path="p", box=Box(0.0, 100.0, 100.0, 20.0), scroll_w=300),
        ]
        issues = find_issues(page(els))
        self.assertEqual([i.path for i in issues], ["div.card", "p"])


class Clipped(unittest.TestCase):
    def test_clipped_within_tolerance_none(self):
        self.assertEqual(find_issues(page([el(0, scroll_w=101, overflow_x="hidden")])), [])

    def test_clipped_beyond_tolerance(self):
        issues = find_issues(page([el(0, path="p.t", scroll_w=102, overflow_x="hidden")]))
        self.assertEqual(checks(issues), ["clipped"])
        self.assertEqual(issues[0].path, "p.t")

    def test_ellipsis_with_wider_content_is_clipped_once(self):
        issues = find_issues(page([el(0, text_overflow="ellipsis", overflow_x="hidden", scroll_w=300)]))
        self.assertEqual(checks(issues), ["clipped"])

    def test_ellipsis_within_tolerance_none(self):
        self.assertEqual(find_issues(page([el(0, text_overflow="ellipsis", overflow_x="hidden", scroll_w=101)])), [])

    def test_ellipsis_without_wider_content_none(self):
        self.assertEqual(find_issues(page([el(0, text_overflow="ellipsis", overflow_x="hidden")])), [])

    def test_clip_text_overflow_alone_is_not_clipped(self):
        self.assertEqual(find_issues(page([el(0, text_overflow="clip")])), [])


class Overlap(unittest.TestCase):
    def pair(self, b_x=50.0, b_y=0.0, b_w=100.0, b_h=20.0, **b_over):
        a = el(0, parent=None, path="div.a", box=Box(0.0, 0.0, 100.0, 20.0))
        b = el(1, parent=None, path="div.b", box=Box(b_x, b_y, b_w, b_h), **b_over)
        return find_issues(page([a, b]))

    def test_siblings_intersecting_flag_earlier_and_name_later(self):
        issues = self.pair()
        self.assertEqual(checks(issues), ["overlap"])
        self.assertEqual(issues[0].path, "div.a")
        self.assertIn("div.b", issues[0].message)

    def test_one_px_intersection_tolerated_two_px_flagged_x(self):
        self.assertEqual(self.pair(b_x=99.0), [])  # 1 px
        self.assertEqual(checks(self.pair(b_x=98.0)), ["overlap"])  # 2 px

    def test_one_px_intersection_tolerated_two_px_flagged_y(self):
        self.assertEqual(self.pair(b_x=0.0, b_y=19.0), [])
        self.assertEqual(checks(self.pair(b_x=0.0, b_y=18.0)), ["overlap"])

    def test_intersect_on_one_axis_only_is_no_overlap(self):
        self.assertEqual(self.pair(b_x=50.0, b_y=500.0), [])  # x overlaps, y far
        self.assertEqual(self.pair(b_x=500.0, b_y=0.0), [])  # y overlaps, x far

    def test_touching_edges_no_overlap(self):
        self.assertEqual(self.pair(b_x=100.0), [])

    def test_different_parents_never_overlap(self):
        p0 = el(0, path="div.p0", box=Box(0.0, 0.0, 400.0, 400.0))
        p1 = el(1, path="div.p1", box=Box(0.0, 1000.0, 400.0, 400.0))
        a = el(2, parent=0, path="div.a", box=Box(0.0, 0.0, 100.0, 20.0))
        b = el(3, parent=1, path="div.b", box=Box(0.0, 0.0, 100.0, 20.0))
        self.assertEqual(only(find_issues(page([p0, p1, a, b])), "overlap"), [])

    def test_parent_and_child_are_not_siblings(self):
        p = el(0, path="div.p", box=Box(0.0, 0.0, 200.0, 200.0))
        c = el(1, parent=0, path="div.c", box=Box(10.0, 10.0, 50.0, 50.0))
        self.assertEqual(only(find_issues(page([p, c])), "overlap"), [])

    def test_siblings_under_same_nonnull_parent_flagged(self):
        p = el(0, path="div.p", box=Box(0.0, 1000.0, 400.0, 400.0))
        a = el(1, parent=0, path="div.a", box=Box(0.0, 0.0, 100.0, 20.0))
        b = el(2, parent=0, path="div.b", box=Box(50.0, 0.0, 100.0, 20.0))
        issues = only(find_issues(page([p, a, b])), "overlap")
        self.assertEqual([i.path for i in issues], ["div.a"])

    def test_absolute_and_fixed_excluded_on_either_side(self):
        for pos in ("absolute", "fixed"):
            with self.subTest(later=pos):
                self.assertEqual(self.pair(position=pos), [])
            with self.subTest(earlier=pos):
                a = el(0, path="div.a", position=pos, box=Box(0.0, 0.0, 100.0, 20.0))
                b = el(1, path="div.b", box=Box(50.0, 0.0, 100.0, 20.0))
                self.assertEqual(find_issues(page([a, b])), [])

    def test_in_flow_positions_included(self):
        for pos in ("static", "relative", "sticky"):
            with self.subTest(position=pos):
                self.assertEqual(checks(self.pair(position=pos)), ["overlap"])

    def test_one_issue_per_pair_on_earlier_element(self):
        # Three mutually overlapping siblings = 3 pairs: (0,1) (0,2) (1,2).
        boxes = [Box(0.0, 0.0, 100.0, 20.0)] * 3
        els = [el(i, path=f"div.s{i}", box=boxes[i]) for i in range(3)]
        issues = only(find_issues(page(els)), "overlap")
        self.assertEqual([i.path for i in issues], ["div.s0", "div.s0", "div.s1"])
        self.assertNotIn("div.s2", [i.path for i in issues])


class TapTarget(unittest.TestCase):
    def tap(self, width=375, w=30.0, h=30.0, tappable=True):
        e = el(0, path="button.b", tappable=tappable, box=Box(0.0, 0.0, w, h))
        return find_issues(page([e], width=width, page_scroll_width=width))

    def test_small_tappable_flagged_on_mobile(self):
        issues = self.tap()
        self.assertEqual(checks(issues), ["tap-target"])
        self.assertEqual(issues[0].path, "button.b")

    def test_width_600_runs_601_does_not(self):
        self.assertEqual(checks(self.tap(width=600)), ["tap-target"])
        self.assertEqual(self.tap(width=601), [])

    def test_exactly_44_ok_below_flagged_each_axis(self):
        self.assertEqual(self.tap(w=44.0, h=44.0), [])
        self.assertEqual(checks(self.tap(w=43.0, h=44.0)), ["tap-target"])
        self.assertEqual(checks(self.tap(w=44.0, h=43.0)), ["tap-target"])
        self.assertEqual(checks(self.tap(w=44.0, h=30.0)), ["tap-target"])

    def test_non_tappable_small_element_ignored(self):
        self.assertEqual(self.tap(tappable=False), [])


class Contrast(unittest.TestCase):
    def ctr(self, color="rgb(0, 0, 0)", bg="rgb(255, 255, 255)", text="hello", size=16.0, weight=400):
        e = el(0, text=text, color=color, background=bg, font_size_px=size, font_weight=weight)
        return find_issues(page([e]))

    @staticmethod
    def gray(v):
        return f"rgb({v}, {v}, {v})"

    def test_black_on_white_ok(self):
        self.assertEqual(self.ctr(), [])

    def test_low_contrast_flagged_with_two_decimal_ratio(self):
        issues = self.ctr(color=self.gray(170))  # #aaa on white = 2.32
        self.assertEqual(checks(issues), ["contrast"])
        self.assertIn("2.32", issues[0].message)

    def test_normal_text_threshold_4_5(self):
        self.assertEqual(self.ctr(color=self.gray(118)), [])  # #767676 = 4.54
        issues = self.ctr(color=self.gray(119))  # #777 = 4.48
        self.assertEqual(checks(issues), ["contrast"])
        self.assertIn("4.48", issues[0].message)

    def test_large_text_24px_uses_3_0(self):
        self.assertEqual(self.ctr(color=self.gray(119), size=24.0), [])  # 4.48 >= 3
        self.assertEqual(checks(self.ctr(color=self.gray(119), size=23.9)), ["contrast"])

    def test_large_text_threshold_3_0_both_sides(self):
        self.assertEqual(self.ctr(color=self.gray(148), size=24.0), [])  # ~3.03
        self.assertEqual(checks(self.ctr(color=self.gray(152), size=24.0)), ["contrast"])  # ~2.88

    def test_bold_18_66_is_large_but_not_semibold_or_smaller(self):
        self.assertEqual(self.ctr(color=self.gray(119), size=18.66, weight=700), [])
        self.assertEqual(checks(self.ctr(color=self.gray(119), size=18.66, weight=600)), ["contrast"])
        self.assertEqual(checks(self.ctr(color=self.gray(119), size=18.6, weight=700)), ["contrast"])

    def test_alpha_blended_over_background(self):
        # Opaque black passes; the same black at 50 % blends to mid gray (~3.98) and fails at 16 px.
        self.assertEqual(self.ctr(color="rgba(0, 0, 0, 1)"), [])
        self.assertEqual(checks(self.ctr(color="rgba(0, 0, 0, 0.5)")), ["contrast"])
        # ...but passes as large text (>= 3.0), proving blending, not raw rgb, is used.
        self.assertEqual(self.ctr(color="rgba(0, 0, 0, 0.5)", size=24.0), [])
        # 20 % black blends to ~#ccc (~1.6): fails even as large text.
        self.assertEqual(checks(self.ctr(color="rgba(0, 0, 0, 0.2)", size=24.0)), ["contrast"])

    def test_fully_transparent_text_is_invisible(self):
        issues = self.ctr(color="rgba(0, 0, 0, 0)")
        self.assertEqual(checks(issues), ["contrast"])
        self.assertIn("1.00", issues[0].message)

    def test_unparsable_color_gives_no_issue(self):
        for bad in ("", "not-a-color", "color(srgb 1 0 0)", "rgb(", "rgb(a, b, c)"):
            with self.subTest(color=bad):
                self.assertEqual(self.ctr(color=bad), [])
        self.assertEqual(self.ctr(color=self.gray(200), bg="garbage"), [])

    def test_no_text_no_contrast_issue(self):
        self.assertEqual(self.ctr(color=self.gray(250), text=""), [])

    def test_dark_on_dark_flagged(self):
        self.assertEqual(checks(self.ctr(color=self.gray(40), bg=self.gray(20))), ["contrast"])


class ConsoleAndRequests(unittest.TestCase):
    def test_one_issue_per_console_text_in_order(self):
        issues = find_issues(page(console=("first boom", "second boom")))
        self.assertEqual(checks(issues), ["console", "console"])
        self.assertEqual([i.path for i in issues], ["console", "console"])
        self.assertIn("first boom", issues[0].message)
        self.assertIn("second boom", issues[1].message)
        self.assertIsNone(issues[0].key)

    def test_one_issue_per_failed_request_path_is_url(self):
        failed = (
            FailedRequest(url="http://x/nope.png", reason="404"),
            FailedRequest(url="http://x/a.js", reason="net::ERR_FAILED"),
        )
        issues = find_issues(page(failed=failed))
        self.assertEqual(checks(issues), ["request", "request"])
        self.assertEqual([i.path for i in issues], ["http://x/nope.png", "http://x/a.js"])
        self.assertIn("404", issues[0].message)
        self.assertIn("net::ERR_FAILED", issues[1].message)


class Ordering(unittest.TestCase):
    def test_report_order_is_checks_order_then_element_index(self):
        e0 = el(0, path="a.t", tappable=True, box=Box(0.0, 0.0, 30.0, 30.0))
        e1 = el(1, path="p.c", text="x", color="rgb(170, 170, 170)", box=Box(0.0, 100.0, 100.0, 20.0))
        e2 = el(2, path="div.o", scroll_w=500, box=Box(0.0, 200.0, 100.0, 20.0))
        e3 = el(3, path="div.o2", scroll_w=500, box=Box(0.0, 300.0, 100.0, 20.0))
        e4 = el(4, path="div.cl", scroll_w=500, overflow_x="hidden", box=Box(0.0, 400.0, 100.0, 20.0))
        facts = page(
            [e0, e1, e2, e3, e4],
            width=375,
            page_scroll_width=500,
            console=("err",),
            failed=(FailedRequest("http://x/n.png", "404"),),
        )
        issues = find_issues(facts)
        self.assertEqual(
            [(i.check, i.path) for i in issues],
            [
                ("page-scroll", "document"),
                ("overflow", "div.o"),
                ("overflow", "div.o2"),
                ("clipped", "div.cl"),
                ("tap-target", "a.t"),
                ("contrast", "p.c"),
                ("console", "console"),
                ("request", "http://x/n.png"),
            ],
        )

    def test_same_check_ordered_by_element_index(self):
        els = [el(0, scroll_w=500), el(1), el(2, scroll_w=500)]
        issues = find_issues(page(els))
        self.assertEqual([i.path for i in issues], ["div.e0", "div.e2"])

    def test_overlap_precedes_tap_target(self):
        a = el(0, path="a", tappable=True, box=Box(0.0, 0.0, 30.0, 30.0))
        b = el(1, path="b", box=Box(10.0, 0.0, 30.0, 30.0))
        issues = find_issues(page([a, b], width=375, page_scroll_width=375))
        self.assertEqual(checks(issues), ["overlap", "tap-target"])

    def test_issue_type_and_check_membership(self):
        facts = page([el(0, key="hero", scroll_w=500)], console=("c",))
        for issue in find_issues(facts):
            self.assertIsInstance(issue, InspectIssue)
            self.assertIn(issue.check, ins.CHECKS)
        self.assertEqual(find_issues(facts)[0].key, "hero")


class Rows(unittest.TestCase):
    def test_only_row_elements_in_document_order(self):
        els = [
            el(0, path="div.a", key="a", row=True, styles={"display": "block"}),
            el(1, path="div.b", row=False),
            el(2, path="div.c", row=True, styles={"color": "rgb(0, 0, 0)"}, box=Box(1.0, 2.0, 3.0, 4.0)),
        ]
        out = rows(page(els))
        self.assertEqual([r.path for r in out], ["div.a", "div.c"])
        self.assertEqual([r.key for r in out], ["a", None])
        self.assertIsInstance(out[0], ElementRow)
        self.assertEqual(out[0].styles, {"display": "block"})
        self.assertEqual(out[1].box, Box(1.0, 2.0, 3.0, 4.0))

    def test_no_row_elements_empty(self):
        self.assertEqual(rows(page([el(0), el(1)])), [])

    def test_rows_independent_of_issues(self):
        facts = page([el(0, row=True, scroll_w=500)])
        self.assertEqual(len(rows(facts)), 1)
        self.assertEqual(checks(find_issues(facts)), ["overflow"])


if __name__ == "__main__":
    unittest.main()
