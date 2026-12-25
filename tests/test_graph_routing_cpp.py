import concurrent.futures
import unittest

import graph_routing
from graph_routing import (
    CARD_WIDTH,
    _route_family_connectors,
    graph_routing_dimensions,
    route_family_connectors,
)


def _sample_positions(layout, families, scale=0.62):
    base_col, base_ch, base_rs = graph_routing_dimensions(layout, families)
    margin = 48 * scale
    cw = CARD_WIDTH * scale
    ch = base_ch * scale
    cs = base_col * scale
    rs = base_rs * scale
    max_gen = max(g for g, _ in layout.values())
    positions = {
        pid: (margin + (max_gen - g) * cs + cw / 2, margin + r * rs + ch / 2)
        for pid, (g, r) in layout.items()
    }
    return positions, cw, ch, cs


class CppGraphRoutingParityTests(unittest.TestCase):
    def test_cpp_extension_is_loaded(self):
        self.assertTrue(
            graph_routing.USING_CPP_ROUTING,
            "Expected compiled _graph_routing_cpp extension to be loaded.",
        )

    def test_strict_routing_matches_python_exactly(self):
        layout = {
            "gf1": (2, 0.0),
            "gm1": (2, 1.0),
            "gf2": (2, 2.5),
            "gm2": (2, 3.5),
            "father": (1, 0.5),
            "uncle": (1, 1.7),
            "mother": (1, 3.0),
            "child1": (0, 0.8),
            "child2": (0, 2.0),
            "child3": (0, 3.2),
        }
        families = [
            {
                "id": "f_gp1",
                "partner1Id": "gf1",
                "partner2Id": "gm1",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "father"}, {"childId": "uncle"}],
            },
            {
                "id": "f_gp2",
                "partner1Id": "gf2",
                "partner2Id": "gm2",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "mother"}],
            },
            {
                "id": "f_parents",
                "partner1Id": "father",
                "partner2Id": "mother",
                "unionType": "marriage",
                "kind": "union",
                "children": [
                    {"childId": "child1"},
                    {"childId": "child2"},
                    {"childId": "child3"},
                ],
            },
        ]
        positions, cw, ch, cs = _sample_positions(layout, families)
        kwargs = dict(
            card_width=cw,
            card_height=ch,
            column_step=cs,
            grid_step=8 * 0.62,
            clearance=10 * 0.62,
            allow_crossings=False,
        )

        cpp_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=True, **kwargs
        )
        py_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=False, **kwargs
        )
        self.assertEqual(cpp_routes, py_routes)

    def test_bridge_crossing_routing_matches_python_exactly(self):
        # Crossed partner-child layout that requires visible bridge crossings.
        layout = {
            "p1": (1, 0.0),
            "p2": (1, 3.0),
            "p3": (1, 1.0),
            "p4": (1, 2.0),
            "c1": (0, 3.0),
            "c2": (0, 0.0),
        }
        families = [
            {
                "id": "f_cross_a",
                "partner1Id": "p1",
                "partner2Id": "p2",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "c1"}],
            },
            {
                "id": "f_cross_b",
                "partner1Id": "p3",
                "partner2Id": "p4",
                "unionType": "partnership",
                "kind": "union",
                "children": [{"childId": "c2"}],
            },
        ]
        positions, cw, ch, cs = _sample_positions(layout, families, scale=1.0)
        kwargs = dict(
            card_width=cw,
            card_height=ch,
            column_step=cs,
            grid_step=8.0,
            clearance=10.0,
            allow_crossings=True,
        )

        cpp_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=True, **kwargs
        )
        py_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=False, **kwargs
        )
        self.assertEqual(cpp_routes, py_routes)

    def test_unroutable_case_raises_same_error_and_bridges_match_python(self):
        layout = {
            "parent1": (6, 10),
            "parent2": (6, 11),
            "child1": (5, 9),
            "child2": (5, 14),
            "parent3": (6, 12),
            "parent4": (6, 13),
            "child3": (5, 10),
        }
        families = [
            {
                "id": "family-a",
                "partner1Id": "parent1",
                "partner2Id": "parent2",
                "children": [{"childId": "child1"}, {"childId": "child2"}],
            },
            {
                "id": "family-b",
                "partner1Id": "parent3",
                "partner2Id": "parent4",
                "children": [{"childId": "child3"}],
            },
        ]
        positions = {
            person_id: (109 if generation == 6 else 843, 49 + (row - 9) * 154)
            for person_id, (generation, row) in layout.items()
        }
        kwargs = dict(
            card_width=218.0,
            card_height=98.0,
            column_step=734.0,
            grid_step=8.0,
            clearance=10.0,
        )
        with self.assertRaises(RuntimeError) as cpp_exc:
            _route_family_connectors(
                layout, families, positions, allow_crossings=False, _use_cpp=True, **kwargs
            )
        with self.assertRaises(RuntimeError) as py_exc:
            _route_family_connectors(
                layout, families, positions, allow_crossings=False, _use_cpp=False, **kwargs
            )
        self.assertEqual(str(cpp_exc.exception), str(py_exc.exception))

        cpp_bridged = _route_family_connectors(
            layout, families, positions, allow_crossings=True, _use_cpp=True, **kwargs
        )
        py_bridged = _route_family_connectors(
            layout, families, positions, allow_crossings=True, _use_cpp=False, **kwargs
        )
        self.assertEqual(cpp_bridged, py_bridged)
        self.assertEqual(
            sum(len(spoke.bridges) for route in cpp_bridged for spoke in route.spokes),
            2,
        )

    def test_spokes_exit_cards_cleanly_without_card_hugging_bends(self):
        layout = {
            "petr": (2, 0.0),
            "mother": (2, 3.0),
            "jana": (1, 0.0),
            "michal": (1, 1.0),
            "katerina": (1, 2.0),
            "nova": (0, 0.5),
        }
        families = [
            {
                "id": "f_parents",
                "partner1Id": "petr",
                "partner2Id": "mother",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "jana"}, {"childId": "michal"}],
            },
            {
                "id": "f_michal",
                "partner1Id": "michal",
                "partner2Id": "katerina",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "nova"}],
            },
        ]
        positions, cw, ch, cs = _sample_positions(layout, families, scale=1.0)
        kwargs = dict(
            card_width=cw,
            card_height=ch,
            column_step=cs,
            grid_step=8.0,
            clearance=10.0,
            allow_crossings=False,
        )
        cpp_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=True, **kwargs
        )
        py_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=False, **kwargs
        )
        self.assertEqual(cpp_routes, py_routes)

        for route in cpp_routes:
            for spoke in route.spokes:
                bends = len(spoke.points) - 2
                self.assertLessEqual(
                    bends,
                    1,
                    f"Expected at most 1 bend for {spoke.person_id} in {route.family_id}, got {spoke.points}",
                )
        parent_route = next(r for r in cpp_routes if r.family_id == "f_parents")
        by_person = {s.person_id: s for s in parent_route.spokes}
        # Both children share a single clean vertical trunk on the right side of the hub.
        self.assertEqual(by_person["jana"].points[-1][0], by_person["michal"].points[-1][0])
        # Both parents share a single clean vertical trunk on the left side of the hub.
        self.assertEqual(by_person["petr"].points[-1][0], by_person["mother"].points[-1][0])

    def test_same_family_spokes_branch_off_shared_vertical_trunk(self):
        # 2 parents + 3 children (matches the shared-trunk bus layout) and 2 parents + 5 children.
        cases = [
            (
                {
                    "p1": (1, 0.0),
                    "p2": (1, 1.5),
                    "c1": (0, 0.0),
                    "c2": (0, 1.0),
                    "c3": (0, 2.0),
                },
                [
                    {
                        "id": "f_sketch",
                        "partner1Id": "p1",
                        "partner2Id": "p2",
                        "unionType": "marriage",
                        "kind": "union",
                        "children": [
                            {"childId": "c1"},
                            {"childId": "c2"},
                            {"childId": "c3"},
                        ],
                    }
                ],
            ),
            (
                {
                    "p1": (1, 0.5),
                    "p2": (1, 2.5),
                    "c1": (0, 0.0),
                    "c2": (0, 1.0),
                    "c3": (0, 2.0),
                    "c4": (0, 3.0),
                    "c5": (0, 4.0),
                },
                [
                    {
                        "id": "f_large",
                        "partner1Id": "p1",
                        "partner2Id": "p2",
                        "unionType": "marriage",
                        "kind": "union",
                        "children": [
                            {"childId": "c1"},
                            {"childId": "c2"},
                            {"childId": "c3"},
                            {"childId": "c4"},
                            {"childId": "c5"},
                        ],
                    }
                ],
            ),
        ]
        for layout, families in cases:
            positions, cw, ch, cs = _sample_positions(layout, families, scale=1.0)
            kwargs = dict(
                card_width=cw,
                card_height=ch,
                column_step=cs,
                grid_step=8.0,
                clearance=10.0,
                allow_crossings=False,
            )
            cpp_routes = _route_family_connectors(
                layout, families, positions, _use_cpp=True, **kwargs
            )
            py_routes = _route_family_connectors(
                layout, families, positions, _use_cpp=False, **kwargs
            )
            self.assertEqual(cpp_routes, py_routes)
            route = cpp_routes[0]
            hx, hy = route.hub
            trunk_branch_count = 0
            for spoke in route.spokes:
                self.assertLessEqual(
                    len(spoke.points) - 2,
                    1,
                    f"Expected <= 1 bend for {spoke.person_id}: {spoke.points}",
                )
                end_x, end_y = spoke.points[-1]
                if abs(end_y - hy) > route.hub_radius:
                    # T-junction directly onto the shared vertical trunk.
                    self.assertEqual(end_x, hx)
                    trunk_branch_count += 1
            self.assertGreaterEqual(
                trunk_branch_count,
                2,
                f"Expected multiple spokes to branch off the shared trunk in {route.family_id}",
            )

    def test_different_families_never_share_trunk_cells(self):
        # Two overlapping families in the same generation corridor must keep separate trunks.
        layout = {
            "p1": (1, 0.0),
            "p2": (1, 2.0),
            "p3": (1, 1.0),
            "p4": (1, 3.0),
            "c1": (0, 0.0),
            "c2": (0, 2.0),
            "c3": (0, 1.0),
            "c4": (0, 3.0),
        }
        families = [
            {
                "id": "fam_a",
                "partner1Id": "p1",
                "partner2Id": "p2",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "c1"}, {"childId": "c2"}],
            },
            {
                "id": "fam_b",
                "partner1Id": "p3",
                "partner2Id": "p4",
                "unionType": "partnership",
                "kind": "union",
                "children": [{"childId": "c3"}, {"childId": "c4"}],
            },
        ]
        positions, cw, ch, cs = _sample_positions(layout, families, scale=1.0)
        kwargs = dict(
            card_width=cw,
            card_height=ch,
            column_step=cs,
            grid_step=8.0,
            clearance=10.0,
            allow_crossings=True,
        )
        cpp_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=True, **kwargs
        )
        py_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=False, **kwargs
        )
        self.assertEqual(cpp_routes, py_routes)
        route_a, route_b = cpp_routes[0], cpp_routes[1]
        self.assertNotEqual(route_a.hub[0], route_b.hub[0])
        for route, other in ((route_a, route_b), (route_b, route_a)):
            other_hx = other.hub[0]
            for spoke in route.spokes:
                self.assertNotEqual(
                    spoke.points[-1][0],
                    other_hx,
                    f"Spoke {spoke.person_id} of {route.family_id} should not terminate on {other.family_id}'s trunk",
                )

    def test_multi_union_same_side_ports_and_corridor_lanes_avoid_crossings(self):
        # One person with two unions both below them on overlapping lanes:
        # optimal lane ordering (fam_lower left, fam_upper right) plus optimal
        # same-side port ordering routes with 0 crossings in both C++ and Python.
        layout = {
            "p_shared": (1, 0.0),
            "p_partner2": (1, 2.0),
            "c1": (0, 1.0),
            "c2": (0, 2.0),
        }
        families = [
            {
                "id": "fam_upper",
                "partner1Id": "p_shared",
                "partner2Id": None,
                "unionType": "unknown",
                "kind": "union",
                "children": [{"childId": "c1"}],
            },
            {
                "id": "fam_lower",
                "partner1Id": "p_shared",
                "partner2Id": "p_partner2",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "c2"}],
            },
        ]
        positions, cw, ch, cs = _sample_positions(layout, families, scale=1.0)
        kwargs = dict(
            card_width=cw,
            card_height=ch,
            column_step=cs,
            grid_step=8.0,
            clearance=10.0,
            allow_crossings=False,
        )
        cpp_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=True, **kwargs
        )
        py_routes = _route_family_connectors(
            layout, families, positions, _use_cpp=False, **kwargs
        )
        self.assertEqual(cpp_routes, py_routes)
        self.assertEqual(
            sum(len(s.bridges) for r in cpp_routes for s in r.spokes), 0
        )

    def test_non_overlapping_families_in_same_generation_share_centered_hub_x(self):
        # 6 vertically stacked independent couples in generation 1 -> generation 0.
        layout = {}
        families = []
        for idx in range(6):
            r = idx * 3.0
            layout[f"f{idx}"] = (1, r)
            layout[f"m{idx}"] = (1, r + 1.0)
            layout[f"c{idx}"] = (0, r + 0.5)
            families.append(
                {
                    "id": f"fam-{idx}",
                    "partner1Id": f"f{idx}",
                    "partner2Id": f"m{idx}",
                    "unionType": "unknown",
                    "kind": "union",
                    "children": [{"childId": f"c{idx}"}],
                }
            )
        col_step, _ch, _rs = graph_routing_dimensions(layout, families)
        # Gap stays uniform (1 lane), not growing linearly with the 6 stacked families.
        self.assertEqual(col_step - CARD_WIDTH, 264)

        positions, cw, ch, cs = _sample_positions(layout, families, scale=1.0)
        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=cw,
            card_height=ch,
            column_step=cs,
            grid_step=8.0,
            clearance=10.0,
        )
        hub_xs = {route.hub[0] for route in routes}
        self.assertEqual(len(hub_xs), 1)

    def test_concurrent_calls_are_thread_safe(self):
        layout = {
            "p1": (1, 0.0),
            "p2": (1, 1.0),
            "c1": (0, 0.0),
            "c2": (0, 1.0),
        }
        families = [
            {
                "id": "f1",
                "partner1Id": "p1",
                "partner2Id": "p2",
                "unionType": "marriage",
                "kind": "union",
                "children": [{"childId": "c1"}, {"childId": "c2"}],
            }
        ]
        positions, cw, ch, cs = _sample_positions(layout, families)

        def run_once(_index: int):
            return route_family_connectors(
                layout,
                families,
                positions,
                card_width=cw,
                card_height=ch,
                column_step=cs,
                grid_step=8 * 0.62,
                clearance=10 * 0.62,
            )

        expected = run_once(0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(run_once, range(12)))
        for result in results:
            self.assertEqual(result, expected)

    def test_paged_cpp_router_handles_huge_grids_beyond_16m_cells(self):
        import _graph_routing_cpp

        # 40,000,000 cells (flat coarse directory) and 10,000,000,000 cells (sparse hash directory)
        for bounds in ((0, 0, 10_000, 4_000), (0, 0, 100_000, 100_000)):
            blocked_rects = [(15, 5, 25, 15)]
            tasks = [((10, 10), 0, [(30, 10)])]
            raw = _graph_routing_cpp.route_spokes(
                bounds, blocked_rects, [], tasks, False
            )
            self.assertIsNotNone(raw, f"C++ router fell back for bounds {bounds}")
            ok, payload = raw
            self.assertTrue(ok)
            path, bridges = payload[0]
            self.assertEqual(path[0], (10, 10))
            self.assertEqual(path[-1], (30, 10))
            self.assertEqual(bridges, [])
            for x, y in path:
                self.assertFalse(15 <= x <= 25 and 5 <= y <= 15)


if __name__ == "__main__":
    unittest.main()
