import tempfile
import unittest
from pathlib import Path
import sqlite3
import base64
from io import BytesIO
import json
import re

from PIL import Image

from genealogy import (
    GenealogyStore,
    build_graph_layout,
    compute_branch_controls,
    compute_partner_badges,
    select_visible_graph_people,
    format_life_date,
    resolve_graph_genders,
)
from graph_cards import maiden_name_line, person_initials
from graph_routing import graph_routing_dimensions, route_family_connectors
from i18n import t


def _sample_photo(color=(120, 80, 40)) -> bytes:
    output = BytesIO()
    Image.new("RGB", (4, 4), color).save(output, format="JPEG")
    return output.getvalue()


class GraphLayoutTests(unittest.TestCase):
    def test_life_date_symbols_are_normalized(self):
        self.assertEqual(format_life_date("*2005", "*"), "* 2005")
        self.assertEqual(format_life_date("†1812", "†"), "† 1812")
        self.assertEqual(format_life_date("  cca 1840  ", "†"), "† cca 1840")
        self.assertEqual(format_life_date("", "*"), "")

    def test_graph_layout_places_parents_in_older_generations_and_no_nodes_overlap(self):
        people = [
            {"id": "root", "fatherId": "father", "motherId": "mother", "siblingIds": ["sibling"]},
            {"id": "father", "fatherId": "grandparent", "siblingIds": ["mother"]},
            {"id": "mother", "siblingIds": ["father"]},
            {"id": "sibling", "fatherId": "father", "siblingIds": ["root"]},
            {"id": "grandparent", "siblingIds": []},
            {"id": "unrelated", "siblingIds": []},
        ]

        layout = build_graph_layout(people, "root")

        self.assertEqual(set(layout), {person["id"] for person in people})
        self.assertGreater(layout["father"][0], layout["root"][0])
        self.assertGreater(layout["grandparent"][0], layout["father"][0])
        occupied_slots = list(layout.values())
        self.assertEqual(len(occupied_slots), len(set(occupied_slots)))

    def test_graph_layout_places_partners_together_and_children_younger(self):
        people = [
            {"id": "root"},
            {"id": "father"},
            {"id": "mother"},
            {"id": "partner"},
            {"id": "child"},
        ]
        families = [
            {
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [{"childId": "root"}],
            },
            {
                "partner1Id": "root",
                "partner2Id": "partner",
                "children": [{"childId": "child"}],
            },
        ]

        layout = build_graph_layout(people, "root", families)

        self.assertEqual(layout["father"][0], layout["mother"][0])
        self.assertEqual(layout["root"][0], layout["partner"][0])
        self.assertGreater(layout["father"][0], layout["root"][0])
        self.assertLess(layout["child"][0], layout["root"][0])
        self.assertEqual(len(set(layout.values())), len(people))

    def test_graph_layout_centres_parents_on_child_and_keeps_rows_apart(self):
        people = [{"id": name} for name in ("root", "f", "m", "ff", "fm", "mf", "mm")]
        families = [
            {"partner1Id": "f", "partner2Id": "m", "children": [{"childId": "root"}]},
            {"partner1Id": "ff", "partner2Id": "fm", "children": [{"childId": "f"}]},
            {"partner1Id": "mf", "partner2Id": "mm", "children": [{"childId": "m"}]},
        ]

        layout = build_graph_layout(people, "root", families)

        self.assertAlmostEqual(
            layout["root"][1], (layout["f"][1] + layout["m"][1]) / 2
        )
        rows = sorted(layout[name][1] for name in ("ff", "fm", "mf", "mm"))
        self.assertTrue(all(b - a >= 1 for a, b in zip(rows, rows[1:])))

    def test_visible_people_respect_depth_and_sibling_toggle(self):
        people = [{"id": name} for name in ("root", "sib", "f", "m", "gf", "kid")]
        families = [
            {
                "partner1Id": "f",
                "partner2Id": "m",
                "children": [{"childId": "root"}, {"childId": "sib"}],
            },
            {"partner1Id": "gf", "children": [{"childId": "f"}]},
            {"partner1Id": "root", "children": [{"childId": "kid"}]},
        ]
        layout = build_graph_layout(people, "root", families)

        def visible(depth, siblings):
            return select_visible_graph_people(
                people, families, "root", layout, depth, siblings
            )

        self.assertEqual(visible(None, False), {"root", "f", "m", "gf", "kid"})
        self.assertEqual(visible(None, True), {"root", "sib", "f", "m", "gf", "kid"})
        self.assertEqual(visible(1, False), {"root", "f", "m", "kid"})

    def test_visible_people_side_branches_include_cousins_and_partners(self):
        people = [
            {"id": name}
            for name in (
                "root",
                "mom",
                "aunt",
                "uncle_in_law",
                "cousin",
                "cousin_kid",
                "gma",
                "great_aunt",
                "second_cousin",
            )
        ]
        families = [
            {"partner1Id": "mom", "children": [{"childId": "root"}]},
            {"partner1Id": "gma", "children": [{"childId": "mom"}, {"childId": "aunt"}]},
            {
                "partner1Id": "aunt",
                "partner2Id": "uncle_in_law",
                "children": [{"childId": "cousin"}],
            },
            {"partner1Id": "cousin", "children": [{"childId": "cousin_kid"}]},
            {
                "partner1Id": None,
                "partner2Id": None,
                "kind": "sibling_group",
                "children": [{"childId": "gma"}, {"childId": "great_aunt"}],
            },
            {"partner1Id": "great_aunt", "children": [{"childId": "second_cousin"}]},
        ]
        layout = build_graph_layout(people, "root", families)

        siblings_only = select_visible_graph_people(
            people, families, "root", layout, None, True, False
        )
        self.assertIn("aunt", siblings_only)
        self.assertNotIn("cousin", siblings_only)
        self.assertNotIn("uncle_in_law", siblings_only)

        all_branches = select_visible_graph_people(
            people, families, "root", layout, None, True, True
        )
        self.assertEqual(all_branches, {p["id"] for p in people})

        depth_one_branches = select_visible_graph_people(
            people, families, "root", layout, 1, True, True
        )
        self.assertEqual(
            depth_one_branches,
            {"root", "mom", "aunt", "uncle_in_law", "cousin", "cousin_kid"},
        )

    def test_per_branch_collapse_and_expand_controls(self):
        people = [
            {"id": name}
            for name in (
                "root",
                "father",
                "mother",
                "pgf",
                "pgm",
                "pggf",
                "mgf",
                "aunt",
                "uncle",
                "cousin",
                "kid",
                "grandkid",
            )
        ]
        families = [
            {
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [{"childId": "root"}],
            },
            {
                "partner1Id": "pgf",
                "partner2Id": "pgm",
                "children": [{"childId": "father"}],
            },
            {"partner1Id": "pggf", "children": [{"childId": "pgf"}]},
            {"partner1Id": "mgf", "children": [{"childId": "mother"}]},
            {
                "partner1Id": None,
                "partner2Id": None,
                "kind": "sibling_group",
                "children": [{"childId": "mother"}, {"childId": "aunt"}],
            },
            {
                "partner1Id": "aunt",
                "partner2Id": "uncle",
                "children": [{"childId": "cousin"}],
            },
            {"partner1Id": "root", "children": [{"childId": "kid"}]},
            {"partner1Id": "kid", "children": [{"childId": "grandkid"}]},
        ]
        layout = build_graph_layout(people, "root", families)

        # Collapsing father's ancestors hides only paternal grandparents/great-grandparents.
        collapsed_pat = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            None,
            False,
            False,
            collapsed_ancestors={"father"},
        )
        self.assertEqual(
            collapsed_pat, {"root", "father", "mother", "mgf", "kid", "grandkid"}
        )
        controls = compute_branch_controls(people, families, "root", collapsed_pat)
        self.assertEqual(controls["father"]["ancestors"], ("expand", 3))
        self.assertEqual(controls["mother"]["ancestors"], ("collapse", 1))
        self.assertEqual(controls["root"]["descendants"], ("collapse", 2))

        # Expanding only father's branch past max_depth=1 opens pgf/pgm, leaving mgf hidden.
        step_expanded = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            1,
            False,
            False,
            expanded_ancestors={"father"},
        )
        self.assertEqual(
            step_expanded, {"root", "father", "mother", "pgf", "pgm", "kid", "grandkid"}
        )
        step_controls = compute_branch_controls(people, families, "root", step_expanded)
        self.assertEqual(step_controls["pgf"]["ancestors"], ("expand", 1))
        self.assertEqual(step_controls["mother"]["ancestors"], ("expand", 1))

        # Expanding mother's sibling reveals aunt; expanding aunt's descendants reveals cousin+uncle.
        with_aunt = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            1,
            False,
            False,
            expanded_siblings={"mother"},
        )
        self.assertIn("aunt", with_aunt)
        self.assertNotIn("cousin", with_aunt)
        aunt_controls = compute_branch_controls(people, families, "root", with_aunt)
        self.assertEqual(aunt_controls["aunt"]["descendants"], ("expand", 1))

        with_cousin = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            1,
            False,
            False,
            expanded_siblings={"mother"},
            expanded_descendants={"aunt"},
        )
        self.assertIn("cousin", with_cousin)
        self.assertIn("uncle", with_cousin)

        # Collapsing root's descendants hides kid and grandkid.
        collapsed_desc = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            1,
            False,
            False,
            collapsed_descendants={"root"},
        )
        self.assertNotIn("kid", collapsed_desc)
        self.assertNotIn("grandkid", collapsed_desc)
        desc_controls = compute_branch_controls(people, families, "root", collapsed_desc)
        self.assertEqual(desc_controls["root"]["descendants"], ("expand", 2))

    def test_sibling_plus_minus_controls_work_even_when_parents_are_visible(self):
        people = [
            {"id": "root"},
            {"id": "sis"},
            {"id": "bro"},
            {"id": "father"},
            {"id": "mother"},
            {"id": "wife"},
            {"id": "inlaw_f"},
            {"id": "bil"},
            {"id": "nephew"},
        ]
        families = [
            {
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [
                    {"childId": "root"},
                    {"childId": "sis"},
                    {"childId": "bro"},
                ],
            },
            {
                "partner1Id": "root",
                "partner2Id": "wife",
                "children": [],
            },
            {
                "partner1Id": "inlaw_f",
                "partner2Id": None,
                "children": [{"childId": "wife"}, {"childId": "bil"}],
            },
            {
                "partner1Id": "sis",
                "partner2Id": None,
                "children": [{"childId": "nephew"}],
            },
        ]
        layout = build_graph_layout(people, "root", families)

        # Parents are visible, siblings are hidden -> root and wife still get bottom '+' controls.
        base_vis = select_visible_graph_people(
            people, families, "root", layout, None, False, False
        )
        self.assertEqual(base_vis, {"root", "father", "mother", "wife"})
        base_controls = compute_branch_controls(people, families, "root", base_vis)
        self.assertEqual(base_controls["root"]["siblings"], ("expand", 2))
        self.assertEqual(base_controls["wife"]["siblings"], ("expand", 1))

        # Expanding root's siblings reveals sis & bro (even if father was in collapsed_descendants).
        exp_root = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            None,
            False,
            False,
            collapsed_descendants={"father"},
            expanded_siblings={"root"},
        )
        self.assertTrue({"sis", "bro"}.issubset(exp_root))
        exp_controls = compute_branch_controls(
            people, families, "root", exp_root, expanded_siblings={"root"}
        )
        self.assertEqual(exp_controls["root"]["siblings"], ("collapse", 2))
        # Non-spine siblings don't get redundant collapse buttons when all siblings are visible.
        self.assertNotIn("siblings", exp_controls.get("sis", {}))
        self.assertNotIn("siblings", exp_controls.get("bro", {}))

        # Collapsing root's siblings hides sis, bro, and nephew even with show_side_branches=True.
        col_side = select_visible_graph_people(
            people,
            families,
            "root",
            layout,
            None,
            True,
            True,
            collapsed_siblings={"root"},
        )
        self.assertNotIn("sis", col_side)
        self.assertNotIn("bro", col_side)
        self.assertNotIn("nephew", col_side)
        col_controls = compute_branch_controls(people, families, "root", col_side)
        self.assertEqual(col_controls["root"]["siblings"], ("expand", 2))

        # Partner's siblings can also be expanded and collapsed cleanly.
        exp_wife = select_visible_graph_people(
            people, families, "root", layout, None, False, False, expanded_siblings={"wife"}
        )
        self.assertIn("bil", exp_wife)
        wife_controls = compute_branch_controls(
            people, families, "root", exp_wife, expanded_siblings={"wife"}
        )
        self.assertEqual(wife_controls["wife"]["siblings"], ("collapse", 1))
        self.assertNotIn("siblings", wife_controls.get("bil", {}))

    def test_select_visible_graph_people_filters_by_hidden_lineages(self):
        people = [
            {"id": "root", "lineage": "alpha"},
            {"id": "father", "lineage": "alpha"},
            {"id": "mother", "lineage": "beta"},
            {"id": "mgf", "lineage": "beta"},
            {"id": "untagged", "lineage": ""},
        ]
        families = [
            {
                "id": "f1",
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [{"childId": "root"}],
            },
            {
                "id": "f2",
                "partner1Id": "mgf",
                "partner2Id": None,
                "children": [{"childId": "mother"}],
            },
            {
                "id": "f3",
                "partner1Id": "root",
                "partner2Id": "untagged",
                "children": [],
            },
        ]
        layout = build_graph_layout(people, "root", families)
        all_visible = select_visible_graph_people(people, families, "root", layout)
        self.assertEqual(all_visible, {"root", "father", "mother", "mgf", "untagged"})

        without_beta = select_visible_graph_people(
            people, families, "root", layout, hidden_lineages={"beta"}
        )
        self.assertEqual(without_beta, {"root", "father", "untagged"})

        without_other = select_visible_graph_people(
            people, families, "root", layout, hidden_lineages={"other"}
        )
        self.assertEqual(without_other, {"root", "father", "mother", "mgf"})

        none_visible = select_visible_graph_people(
            people, families, "root", layout, hidden_lineages={"alpha", "beta", "other"}
        )
        self.assertEqual(none_visible, set())

    def test_card_initials_and_maiden_name(self):
        self.assertEqual(person_initials({"firstName": "ž. Anna", "lastName": "novák"}), "ŽN")
        self.assertEqual(person_initials({}), "?")
        self.assertEqual(
            maiden_name_line({"lastName": "Nováková", "maidenName": "Dvořáková"}),
            t("née {maiden}", maiden="Dvořáková"),
        )
        self.assertEqual(
            maiden_name_line({"lastName": "Dvořáková", "maidenName": "dvořáková"}), ""
        )

    def test_graph_gender_uses_explicit_value_or_unambiguous_parent_role(self):
        people = [
            {"id": "father", "gender": ""},
            {"id": "mother", "gender": ""},
            {"id": "explicit", "gender": "female"},
            {"id": "conflict", "gender": ""},
            {"id": "unknown", "gender": ""},
        ]
        families = [
            {
                "partner1Id": "father",
                "partner1Role": "father",
                "partner2Id": "mother",
                "partner2Role": "mother",
                "children": [],
            },
            {
                "partner1Id": "explicit",
                "partner1Role": "father",
                "partner2Id": "conflict",
                "partner2Role": "mother",
                "children": [],
            },
            {
                "partner1Id": "conflict",
                "partner1Role": "father",
                "partner2Id": None,
                "partner2Role": "parent",
                "children": [],
            },
        ]

        genders = resolve_graph_genders(people, families)

        self.assertEqual(genders["father"], "male")
        self.assertEqual(genders["mother"], "female")
        self.assertEqual(genders["explicit"], "female")
        self.assertEqual(genders["conflict"], "")
        self.assertEqual(genders["unknown"], "")


class GraphRoutingTests(unittest.TestCase):
    def test_unroutable_family_paths_fall_back_to_marked_bridges(self):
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

        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=218,
            card_height=98,
            column_step=734,
            grid_step=8,
            clearance=10,
        )

        self.assertEqual(len(routes), 2)
        self.assertEqual(
            sum(len(spoke.bridges) for route in routes for spoke in route.spokes),
            2,
        )

    def test_multirow_sibling_family_routes_without_crossings(self):
        layout = {
            "father": (4, 6),
            "mother": (4, 7),
            "sibling1": (3, 3),
            "sibling2": (3, 5),
            "sibling3": (3, 6),
        }
        family = {
            "id": "siblings",
            "partner1Id": "father",
            "partner2Id": "mother",
            "children": [
                {"childId": "sibling1"},
                {"childId": "sibling2"},
                {"childId": "sibling3"},
            ],
        }
        positions = {
            "father": (109, 1021),
            "mother": (109, 1175),
            "sibling1": (843, 559),
            "sibling2": (843, 867),
            "sibling3": (843, 1021),
        }

        routes = route_family_connectors(
            layout,
            [family],
            positions,
            card_width=218,
            card_height=98,
            column_step=734,
            grid_step=8,
            clearance=10,
        )

        segments = [
            (route.family_id, spoke.person_id, spoke.points[-1], first, second)
            for route in routes
            for spoke in route.spokes
            for first, second in zip(spoke.points, spoke.points[1:])
        ]
        self.assertEqual(sum(len(route.spokes) for route in routes), 5)
        for index, first in enumerate(segments):
            for second in segments[index + 1:]:
                if first[1] != second[1]:
                    self.assertFalse(
                        _segments_conflict(first, second),
                        f"Connectors illegally intersect: {first} and {second}",
                    )

    def test_three_siblings_share_a_family_without_crossing_connectors(self):
        people = [{"id": person_id} for person_id in (
            "root",
            "father",
            "mother",
            "sibling1",
            "sibling2",
        )]
        families = [
            {
                "id": "shared-parents",
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [
                    {"childId": "root"},
                    {"childId": "sibling1"},
                    {"childId": "sibling2"},
                ],
            }
        ]
        layout = build_graph_layout(people, "root", families)
        column_step, card_height, row_step = graph_routing_dimensions(layout, families)
        max_generation = max(generation for generation, _row in layout.values())
        positions = {
            person_id: (
                48 + (max_generation - generation) * column_step + 109,
                48 + row * row_step + card_height / 2,
            )
            for person_id, (generation, row) in layout.items()
        }

        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=218,
            card_height=card_height,
            column_step=column_step,
            grid_step=8,
            clearance=10,
        )

        segments = [
            (route.family_id, spoke.person_id, spoke.points[-1], first, second)
            for route in routes
            for spoke in route.spokes
            for first, second in zip(spoke.points, spoke.points[1:])
        ]
        self.assertEqual(sum(len(route.spokes) for route in routes), 5)
        for index, first in enumerate(segments):
            for second in segments[index + 1:]:
                if first[:2] != second[:2]:
                    self.assertFalse(
                        _segments_conflict(first, second),
                        f"Connectors illegally intersect: {first} and {second}",
                    )

    def test_deep_siblings_add_vertical_space_and_route_without_crossings(self):
        people = [{"id": "root"}]
        families = []
        parent_id = "root"
        for generation in range(10):
            partner_id = f"partner-{generation}"
            child_id = f"child-{generation}"
            people.extend(({"id": partner_id}, {"id": child_id}))
            children = [{"childId": child_id}]
            if generation == 9:
                sibling_ids = [f"deep-sibling-{index}" for index in range(3)]
                people.extend({"id": sibling_id} for sibling_id in sibling_ids)
                children.extend({"childId": sibling_id} for sibling_id in sibling_ids)
            families.append(
                {
                    "id": f"family-{generation}",
                    "partner1Id": parent_id,
                    "partner2Id": partner_id,
                    "children": children,
                }
            )
            parent_id = child_id

        layout = build_graph_layout(people, "root", families)
        column_step, card_height, row_step = graph_routing_dimensions(layout, families)
        self.assertGreater(row_step, card_height + 24)
        max_generation = max(generation for generation, _row in layout.values())
        positions = {
            person_id: (
                48 + (max_generation - generation) * column_step + 109,
                48 + row * row_step + card_height / 2,
            )
            for person_id, (generation, row) in layout.items()
        }

        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=218,
            card_height=card_height,
            column_step=column_step,
            grid_step=8,
            clearance=10,
        )

        segments = [
            (route.family_id, spoke.person_id, spoke.points[-1], first, second)
            for route in routes
            for spoke in route.spokes
            for first, second in zip(spoke.points, spoke.points[1:])
        ]
        self.assertEqual(sum(len(route.spokes) for route in routes), 33)
        for index, first in enumerate(segments):
            for second in segments[index + 1:]:
                if first[:2] != second[:2]:
                    self.assertFalse(
                        _segments_conflict(first, second),
                        f"Connectors illegally intersect: {first} and {second}",
                    )

    def test_multiple_partners_split_above_and_below_without_wrapping_cards(self):
        people = [
            {"id": pid}
            for pid in (
                "petr",
                "mother",
                "michal",
                "katerina",
                "veronika",
                "child_k",
                "child_v",
            )
        ]
        families = [
            {
                "id": "f_parents",
                "partner1Id": "petr",
                "partner2Id": "mother",
                "children": [{"childId": "michal"}],
            },
            {
                "id": "f_kat",
                "partner1Id": "michal",
                "partner2Id": "katerina",
                "children": [{"childId": "child_k"}],
            },
            {
                "id": "f_ver",
                "partner1Id": "michal",
                "partner2Id": "veronika",
                "children": [{"childId": "child_v"}],
            },
        ]
        for root_id in ("michal", "petr"):
            layout = build_graph_layout(people, root_id, families)
            # One partner is placed above Michal and one below, with their children matching vertically.
            self.assertLess(layout["veronika"][1], layout["michal"][1])
            self.assertGreater(layout["katerina"][1], layout["michal"][1])
            self.assertLess(layout["child_v"][1], layout["child_k"][1])

            column_step, card_height, row_step = graph_routing_dimensions(layout, families)
            max_generation = max(generation for generation, _row in layout.values())
            positions = {
                person_id: (
                    48 + (max_generation - generation) * column_step + 135,
                    48 + row * row_step + card_height / 2,
                )
                for person_id, (generation, row) in layout.items()
            }
            routes = route_family_connectors(
                layout,
                families,
                positions,
                card_width=270,
                card_height=card_height,
                column_step=column_step,
                grid_step=8,
                clearance=10,
            )
            self.assertEqual(
                sum(len(spoke.bridges) for route in routes for spoke in route.spokes),
                0,
            )
            for route in routes:
                for spoke in route.spokes:
                    self.assertLessEqual(
                        len(spoke.points) - 2,
                        1,
                        f"Unexpected extra bend for {spoke.person_id} ({root_id}): {spoke.points}",
                    )

    def test_asymmetric_ancestor_tree_keeps_parents_compact_and_avoids_bridges(self):
        # Father has deep multi-generation ancestors; mother has none; root has
        # two partners who each have their own father (exact scenario that used
        # to trap partner2's father between father and mother and force a bridge).
        people = [
            {"id": pid}
            for pid in (
                "root",
                "father",
                "mother",
                "p1",
                "p1_dad",
                "p2",
                "p2_dad",
            )
        ]
        families = [
            {
                "id": "f_root_parents",
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [{"childId": "root"}],
            },
            {
                "id": "f_p1",
                "partner1Id": "root",
                "partner2Id": "p1",
                "children": [],
            },
            {
                "id": "f_p2",
                "partner1Id": "root",
                "partner2Id": "p2",
                "children": [],
            },
            {
                "id": "f_p1_dad",
                "partner1Id": "p1_dad",
                "partner2Id": None,
                "children": [{"childId": "p1"}],
            },
            {
                "id": "f_p2_dad",
                "partner1Id": "p2_dad",
                "partner2Id": None,
                "children": [{"childId": "p2"}],
            },
        ]
        # Build a 4-generation binary ancestor tree behind father (14 ancestors).
        frontier = ["father"]
        for gen in range(3):
            next_frontier = []
            for idx, child_id in enumerate(frontier):
                dad = f"anc_{gen}_{idx}_m"
                mom = f"anc_{gen}_{idx}_f"
                people.extend([{"id": dad}, {"id": mom}])
                families.append(
                    {
                        "id": f"fam_{gen}_{idx}",
                        "partner1Id": dad,
                        "partner2Id": mom,
                        "children": [{"childId": child_id}],
                    }
                )
                next_frontier.extend([dad, mom])
            frontier = next_frontier

        layout = build_graph_layout(people, "root", families)
        # Mother stays right next to father in Gen 1 instead of being pushed below
        # father's entire Gen 2-4 ancestor tree.
        self.assertAlmostEqual(layout["mother"][1] - layout["father"][1], 1.2, places=3)
        # Neither partner's father is trapped between father and mother.
        self.assertLess(layout["p2_dad"][1], layout["father"][1])
        self.assertGreater(layout["p1_dad"][1], layout["mother"][1])

        column_step, card_height, row_step = graph_routing_dimensions(layout, families)
        max_generation = max(generation for generation, _row in layout.values())
        positions = {
            person_id: (
                48 + (max_generation - generation) * column_step + 135,
                48 + row * row_step + card_height / 2,
            )
            for person_id, (generation, row) in layout.items()
        }
        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=270,
            card_height=card_height,
            column_step=column_step,
            grid_step=8,
            clearance=10,
        )
        self.assertEqual(
            sum(len(spoke.bridges) for route in routes for spoke in route.spokes),
            0,
        )

    def test_ancestor_siblings_with_own_families_place_outward_without_crossings(self):
        # Father (karel) has siblings (ladislav with partner+children, bohdan)
        # while co-parent (aloisie) sits below him. Siblings must expand above
        # karel with ladislav's spouse outward so karel+aloisie never cross them.
        people = [
            {"id": pid}
            for pid in (
                "root",
                "karel",
                "aloisie",
                "gp_f",
                "gp_m",
                "ladislav",
                "anna",
                "anna_dad",
                "milada",
                "svatava",
                "bohdan",
            )
        ]
        families = [
            {
                "id": "f_gp",
                "partner1Id": "gp_f",
                "partner1Role": "father",
                "partner2Id": "gp_m",
                "partner2Role": "mother",
                "children": [
                    {"childId": "karel"},
                    {"childId": "ladislav"},
                    {"childId": "bohdan"},
                ],
            },
            {
                "id": "f_karel",
                "partner1Id": "karel",
                "partner1Role": "father",
                "partner2Id": "aloisie",
                "partner2Role": "mother",
                "children": [{"childId": "root"}],
            },
            {
                "id": "f_ladislav",
                "partner1Id": "ladislav",
                "partner1Role": "father",
                "partner2Id": "anna",
                "partner2Role": "mother",
                "children": [{"childId": "milada"}, {"childId": "svatava"}],
            },
            {
                "id": "f_anna_dad",
                "partner1Id": "anna_dad",
                "partner1Role": "father",
                "partner2Id": None,
                "children": [{"childId": "anna"}],
            },
        ]
        for root_id in ("root", "milada", "karel"):
            layout = build_graph_layout(people, root_id, families)
            # No sibling sits between karel and aloisie.
            lo = min(layout["karel"][1], layout["aloisie"][1])
            hi = max(layout["karel"][1], layout["aloisie"][1])
            for sibling_id in ("ladislav", "anna", "bohdan"):
                self.assertFalse(
                    lo < layout[sibling_id][1] < hi,
                    f"{sibling_id} wedged between karel and aloisie (root={root_id})",
                )
            column_step, card_height, row_step = graph_routing_dimensions(layout, families)
            max_generation = max(generation for generation, _row in layout.values())
            positions = {
                person_id: (
                    48 + (max_generation - generation) * column_step + 135,
                    48 + row * row_step + card_height / 2,
                )
                for person_id, (generation, row) in layout.items()
            }
            routes = route_family_connectors(
                layout,
                families,
                positions,
                card_width=270,
                card_height=card_height,
                column_step=column_step,
                grid_step=8,
                clearance=10,
            )
            self.assertEqual(
                sum(len(spoke.bridges) for route in routes for spoke in route.spokes),
                0,
                f"Expected 0 crossings for root={root_id}",
            )

    def test_descendant_inlaw_ancestors_do_not_interleave_or_force_crossings(self):
        # Viewing an ancestor (karel) whose child married jiri, while jiri has a
        # multi-generation ancestor tree reaching back to karel's generation and older.
        people = [
            {"id": pid}
            for pid in (
                "karel",
                "aloisie",
                "k_dad",
                "k_mom",
                "k_gdad",
                "k_gmom",
                "bohdana",
                "jiri",
                "j_dad",
                "j_mom",
                "j_gdad",
                "j_gmom",
            )
        ]
        families = [
            {
                "id": "f_k_gp",
                "partner1Id": "k_gdad",
                "partner1Role": "father",
                "partner2Id": "k_gmom",
                "partner2Role": "mother",
                "children": [{"childId": "k_dad"}],
            },
            {
                "id": "f_k_p",
                "partner1Id": "k_dad",
                "partner1Role": "father",
                "partner2Id": "k_mom",
                "partner2Role": "mother",
                "children": [{"childId": "karel"}],
            },
            {
                "id": "f_karel",
                "partner1Id": "karel",
                "partner1Role": "father",
                "partner2Id": "aloisie",
                "partner2Role": "mother",
                "children": [{"childId": "bohdana"}],
            },
            {
                "id": "f_bohdana",
                "partner1Id": "jiri",
                "partner1Role": "father",
                "partner2Id": "bohdana",
                "partner2Role": "mother",
                "children": [],
            },
            {
                "id": "f_j_p",
                "partner1Id": "j_dad",
                "partner1Role": "father",
                "partner2Id": "j_mom",
                "partner2Role": "mother",
                "children": [{"childId": "jiri"}],
            },
            {
                "id": "f_j_gp",
                "partner1Id": "j_gdad",
                "partner1Role": "father",
                "partner2Id": "j_gmom",
                "partner2Role": "mother",
                "children": [{"childId": "j_dad"}],
            },
        ]
        layout = build_graph_layout(people, "karel", families)
        # Karel and Aloisie stay completely above Jiri's parents in gen 0.
        self.assertLess(max(layout["karel"][1], layout["aloisie"][1]), min(layout["j_dad"][1], layout["j_mom"][1]))
        column_step, card_height, row_step = graph_routing_dimensions(layout, families)
        max_generation = max(generation for generation, _row in layout.values())
        positions = {
            person_id: (
                48 + (max_generation - generation) * column_step + 135,
                48 + row * row_step + card_height / 2,
            )
            for person_id, (generation, row) in layout.items()
        }
        routes = route_family_connectors(
            layout,
            families,
            positions,
            card_width=270,
            card_height=card_height,
            column_step=column_step,
            grid_step=8,
            clearance=10,
        )
        self.assertEqual(
            sum(len(spoke.bridges) for route in routes for spoke in route.spokes),
            0,
        )

    def test_siblings_stay_adjacent_between_parent_side_branch_cousins(self):
        # Root (michal) and sibling (jana) must stay right next to each other
        # between father's side-branch cousins (above) and mother's side-branch
        # cousins (below), never pushed past cousins to the opposite side.
        for with_partner in (False, True):
            people = [
                {"id": pid}
                for pid in (
                    "michal",
                    "jana",
                    "petr",
                    "sylva",
                    "p_dad",
                    "p_mom",
                    "p_uncle",
                    "cousin_p1",
                    "cousin_p2",
                    "cousin_p3",
                    "s_dad",
                    "s_mom",
                    "s_aunt",
                    "cousin_s1",
                    "cousin_s2",
                    "cousin_s3",
                )
            ]
            families = [
                {
                    "id": "f_ps",
                    "partner1Id": "petr",
                    "partner1Role": "father",
                    "partner2Id": "sylva",
                    "partner2Role": "mother",
                    "children": [{"childId": "michal"}, {"childId": "jana"}],
                },
                {
                    "id": "f_p_gp",
                    "partner1Id": "p_dad",
                    "partner1Role": "father",
                    "partner2Id": "p_mom",
                    "partner2Role": "mother",
                    "children": [{"childId": "petr"}, {"childId": "p_uncle"}],
                },
                {
                    "id": "f_uncle",
                    "partner1Id": "p_uncle",
                    "partner2Id": None,
                    "children": [
                        {"childId": "cousin_p1"},
                        {"childId": "cousin_p2"},
                        {"childId": "cousin_p3"},
                    ],
                },
                {
                    "id": "f_s_gp",
                    "partner1Id": "s_dad",
                    "partner1Role": "father",
                    "partner2Id": "s_mom",
                    "partner2Role": "mother",
                    "children": [{"childId": "sylva"}, {"childId": "s_aunt"}],
                },
                {
                    "id": "f_aunt",
                    "partner1Id": "s_aunt",
                    "partner2Id": None,
                    "children": [
                        {"childId": "cousin_s1"},
                        {"childId": "cousin_s2"},
                        {"childId": "cousin_s3"},
                    ],
                },
            ]
            if with_partner:
                people.append({"id": "m_partner"})
                families.append(
                    {
                        "id": "f_mp",
                        "partner1Id": "michal",
                        "partner2Id": "m_partner",
                        "children": [],
                    }
                )
            layout = build_graph_layout(people, "michal", families)
            self.assertAlmostEqual(
                abs(layout["michal"][1] - layout["jana"][1]),
                1.2,
                places=3,
                msg=f"Siblings michal and jana drifted apart (with_partner={with_partner})",
            )
            column_step, card_height, row_step = graph_routing_dimensions(layout, families)
            max_generation = max(generation for generation, _row in layout.values())
            positions = {
                person_id: (
                    48 + (max_generation - generation) * column_step + 135,
                    48 + row * row_step + card_height / 2,
                )
                for person_id, (generation, row) in layout.items()
            }
            routes = route_family_connectors(
                layout,
                families,
                positions,
                card_width=270,
                card_height=card_height,
                column_step=column_step,
                grid_step=8,
                clearance=10,
            )
            self.assertEqual(
                sum(len(spoke.bridges) for route in routes for spoke in route.spokes),
                0,
                f"Expected 0 crossings (with_partner={with_partner})",
            )


def _segments_intersect(
    first_start: tuple[float, float],
    first_end: tuple[float, float],
    second_start: tuple[float, float],
    second_end: tuple[float, float],
) -> bool:
    if first_start[0] == first_end[0] and second_start[0] == second_end[0]:
        return (
            first_start[0] == second_start[0]
            and max(min(first_start[1], first_end[1]), min(second_start[1], second_end[1]))
            <= min(max(first_start[1], first_end[1]), max(second_start[1], second_end[1]))
        )
    if first_start[1] == first_end[1] and second_start[1] == second_end[1]:
        return (
            first_start[1] == second_start[1]
            and max(min(first_start[0], first_end[0]), min(second_start[0], second_end[0]))
            <= min(max(first_start[0], first_end[0]), max(second_start[0], second_end[0]))
        )
    vertical_start, vertical_end = (
        (first_start, first_end)
        if first_start[0] == first_end[0]
        else (second_start, second_end)
    )
    horizontal_start, horizontal_end = (
        (second_start, second_end)
        if first_start[0] == first_end[0]
        else (first_start, first_end)
    )
    return (
        min(vertical_start[1], vertical_end[1])
        <= horizontal_start[1]
        <= max(vertical_start[1], vertical_end[1])
        and min(horizontal_start[0], horizontal_end[0])
        <= vertical_start[0]
        <= max(horizontal_start[0], horizontal_end[0])
    )


def _segments_conflict(
    first: tuple[str, str, tuple[float, float], tuple[float, float], tuple[float, float]],
    second: tuple[str, str, tuple[float, float], tuple[float, float], tuple[float, float]],
) -> bool:
    """Return True if two spoke segments cross or overlap illegally.

    Same-family spokes may meet cleanly at a single trunk junction point where
    one spoke terminates onto another spoke's shared vertical trunk, but never
    overlap along a segment or cross through each other. Different-family spokes
    may not intersect at all.
    """
    fam_a, _person_a, term_a, a0, a1 = first
    fam_b, _person_b, term_b, b0, b1 = second
    if not _segments_intersect(a0, a1, b0, b1):
        return False
    if fam_a != fam_b:
        return True
    if a0[0] == a1[0] and b0[0] == b1[0]:
        lo = max(min(a0[1], a1[1]), min(b0[1], b1[1]))
        hi = min(max(a0[1], a1[1]), max(b0[1], b1[1]))
        if lo < hi:
            return True
        point = (a0[0], lo)
        return point != term_a and point != term_b
    if a0[1] == a1[1] and b0[1] == b1[1]:
        lo = max(min(a0[0], a1[0]), min(b0[0], b1[0]))
        hi = min(max(a0[0], a1[0]), max(b0[0], b1[0]))
        if lo < hi:
            return True
        point = (lo, a0[1])
        return point != term_a and point != term_b
    vx = a0[0] if a0[0] == a1[0] else b0[0]
    hy = b0[1] if a0[0] == a1[0] else a0[1]
    point = (vx, hy)
    return point != term_a and point != term_b


class GenealogyStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = GenealogyStore(Path(self.temp_dir.name) / "tree.sqlite3")

    def tearDown(self):
        self.store.close()
        self.temp_dir.cleanup()

    def test_add_relatives_and_reject_ancestry_cycle(self):
        child_id = self.store.add_person({"firstName": "Anna"})
        father_id = self.store.add_relative(child_id, "father")
        sibling_id = self.store.add_relative(child_id, "sibling")
        grandchild_id = self.store.add_relative(child_id, "child", "mother")

        self.assertEqual(self.store.get_person(child_id)["fatherId"], father_id)
        self.assertEqual(self.store.get_person(sibling_id)["fatherId"], father_id)
        self.assertEqual(self.store.get_person(child_id)["siblingIds"], [sibling_id])
        self.store.save_person(sibling_id, {"firstName": "Marie"})
        self.assertEqual(
            self.store.get_person(sibling_id)["isSiblingOf"], child_id
        )
        self.assertEqual(self.store.get_person(grandchild_id)["motherId"], child_id)

        with self.assertRaisesRegex(
            ValueError, re.escape(t("Cannot create a cycle in the family tree."))
        ):
            self.store.save_person(father_id, {"fatherId": child_id})

    def test_add_partner_creates_new_or_links_existing_with_union_type(self):
        jan_id = self.store.add_person(
            {"firstName": "Jan", "lastName": "Novák", "gender": "male", "lineage": "other"}
        )

        # Create a brand new partner with explicit union type.
        marie_id, family_id = self.store.add_partner(
            jan_id,
            union_type="marriage",
            partner_values={"firstName": "Marie", "lastName": "Nováková", "gender": "female"},
        )
        marie = self.store.get_person(marie_id)
        self.assertIsNotNone(marie)
        self.assertEqual(marie["firstName"], "Marie")
        self.assertEqual(marie["gender"], "female")
        families = self.store.list_families(jan_id)
        created = next(f for f in families if f["id"] == family_id)
        self.assertEqual(created["unionType"], "marriage")
        self.assertEqual(created["partner1Role"], "father")
        self.assertEqual(created["partner2Role"], "mother")

        # Link an existing person of the same gender -> roles normalize cleanly to 'parent'.
        petr_id = self.store.add_person({"firstName": "Petr", "gender": "male"})
        linked_id, fam2_id = self.store.add_partner(
            jan_id, union_type="partnership", partner_id=petr_id
        )
        self.assertEqual(linked_id, petr_id)
        fam2 = next(f for f in self.store.list_families(jan_id) if f["id"] == fam2_id)
        self.assertEqual(fam2["unionType"], "partnership")
        self.assertEqual(fam2["partner1Role"], "parent")
        self.assertEqual(fam2["partner2Role"], "parent")

        # Empty partner values fall back to localized placeholder name.
        anon_id, _ = self.store.add_partner(jan_id, union_type="unmarried")
        self.assertEqual(self.store.get_person(anon_id)["firstName"], t("New partner"))

        # Self-partnership is rejected.
        with self.assertRaises(ValueError):
            self.store.add_partner(jan_id, partner_id=jan_id)

    def test_lineages_are_stored_in_database_and_survive_backup(self):
        keys = [item["key"] for item in self.store.list_lineages()]
        self.assertEqual(keys, ["other"])

        key = self.store.add_lineage("Čech & Žák", "#112233")
        self.assertEqual(key, "cech_zak")
        person_id = self.store.add_person({"firstName": "Anna", "lineage": key})
        self.store.update_lineage(key, "Čech", "#445566")
        self.assertIn(
            {"key": key, "label": "Čech", "color": "#445566"},
            self.store.list_lineages(),
        )
        with self.assertRaisesRegex(ValueError, "#rrggbb"):
            self.store.update_lineage(key, "Čech", "red")

        backup = self.store.export_backup()
        self.store.delete_lineage(key)
        self.assertEqual(self.store.get_person(person_id)["lineage"], "other")
        with self.assertRaises(ValueError):
            self.store.delete_lineage("other")

        self.store.import_backup(backup)
        self.assertIn(key, [item["key"] for item in self.store.list_lineages()])
        self.assertEqual(self.store.get_person(person_id)["lineage"], key)

    def test_appearance_mode_persists_and_rejects_unsupported_values(self):
        self.store.appearance_mode = "Dark"
        self.assertEqual(self.store.appearance_mode, "Dark")
        with self.assertRaisesRegex(
            ValueError, re.escape(t("Appearance mode must be Light or Dark."))
        ):
            self.store.appearance_mode = "System"

    def test_third_sibling_joins_the_same_family_and_is_linked_to_both_siblings(self):
        first_id = self.store.add_person({"firstName": "Anna"})
        self.store.add_relative(first_id, "father")
        self.store.add_relative(first_id, "mother")
        second_id = self.store.add_relative(first_id, "sibling")
        third_id = self.store.add_relative(second_id, "sibling")

        children = [
            child["childId"]
            for family in self.store.list_families()
            if first_id in {child["childId"] for child in family["children"]}
            for child in family["children"]
        ]

        self.assertEqual(set(children), {first_id, second_id, third_id})
        self.assertEqual(len(children), 3)
        self.assertEqual(
            set(self.store.get_person(first_id)["siblingIds"]),
            {second_id, third_id},
        )
        self.assertEqual(
            set(self.store.get_person(second_id)["siblingIds"]),
            {first_id, third_id},
        )

    def test_backup_round_trip_allows_child_before_parent(self):
        backup = {
            "title": "Rodinný strom",
            "rootId": "child",
            "people": {
                "child": {
                    "id": "child",
                    "firstName": "Eva",
                    "fatherId": "father",
                    "siblingIds": ["sibling"],
                },
                "sibling": {
                    "id": "sibling",
                    "firstName": "Jan",
                    "siblingIds": ["child"],
                },
                "father": {"id": "father", "firstName": "Pavel"},
            },
            "photos": [],
        }

        self.store.import_backup(backup)
        exported = self.store.export_backup()

        self.assertEqual(exported["title"], "Rodinný strom")
        self.assertEqual(exported["people"]["child"]["fatherId"], "father")
        self.assertEqual(exported["people"]["child"]["siblingIds"], ["sibling"])
        self.assertEqual(exported["rootId"], "child")

    def test_invalid_backup_does_not_replace_existing_people(self):
        existing_id = self.store.add_person({"firstName": "Ponechat"})

        with self.assertRaisesRegex(
            ValueError, re.escape(t("Root person in backup does not exist."))
        ):
            self.store.import_backup(
                {"rootId": "missing", "people": {"person": {"id": "person"}}}
            )

        self.assertEqual(self.store.get_person(existing_id)["firstName"], "Ponechat")

    def test_single_mother_family_round_trips_and_legacy_duplicate_empty_roles_import(self):
        mother_id = self.store.add_person({"firstName": "Jana", "lastName": "Nováková"})
        child_id = self.store.add_person(
            {"firstName": "Petra", "lastName": "Nováková", "motherId": mother_id}
        )
        family = self.store.list_families(mother_id)[0]
        self.assertEqual(family["partner1Role"], "mother")
        self.assertEqual(family["partner2Role"], "parent")

        backup = self.store.export_backup()
        other_store = GenealogyStore(Path(self.temp_dir.name) / "roundtrip.rodokmen")
        try:
            other_store.import_backup(backup)
            self.assertEqual(other_store.get_person(child_id)["motherId"], mother_id)

            # Simulate older exported backup where empty partner2 had role='mother'.
            legacy_backup = self.store.export_backup()
            legacy_backup["families"][0]["partner2Role"] = "mother"
            legacy_backup["families"].append(
                {
                    "id": "orphaned-mother-family",
                    "partner1Id": None,
                    "partner2Id": None,
                    "unionType": "unknown",
                    "partner1Role": "mother",
                    "partner2Role": "mother",
                    "kind": "union",
                    "children": [],
                }
            )
            other_store.import_backup(legacy_backup)
            self.assertEqual(other_store.get_person(child_id)["motherId"], mother_id)

            # Two actual partners with identical non-parent roles are still rejected.
            second_id = other_store.add_person({"firstName": "Eva", "lastName": "Nováková"})
            invalid_backup = other_store.export_backup()
            invalid_backup["families"][0]["partner2Id"] = second_id
            invalid_backup["families"][0]["partner2Role"] = "mother"
            with self.assertRaises(ValueError):
                other_store.import_backup(invalid_backup)
        finally:
            other_store.close()

    def test_save_family_updates_union_type_without_duplicating_or_losing_children(self):
        mother_id = self.store.add_person({"firstName": "Anna", "lastName": "Nováková"})
        father_id = self.store.add_person({"firstName": "Jan", "lastName": "Novák"})
        child_id = self.store.add_person(
            {"firstName": "Petr", "lastName": "Novák", "fatherId": father_id, "motherId": mother_id}
        )
        family = self.store.list_families(father_id)[0]
        self.assertEqual(family["unionType"], "unknown")

        # Update union type and swap partner order while keeping valid roles.
        self.store.save_family(
            family["id"],
            {
                "partner1Id": mother_id,
                "partner2Id": father_id,
                "partner1Role": "mother",
                "partner2Role": "father",
                "unionType": "partnership",
            },
        )
        families = self.store.list_families()
        self.assertEqual(len(families), 1)
        self.assertEqual(families[0]["id"], family["id"])
        self.assertEqual(families[0]["unionType"], "partnership")
        self.assertEqual([c["childId"] for c in families[0]["children"]], [child_id])
        self.assertEqual(self.store.get_person(child_id)["fatherId"], father_id)
        self.assertEqual(self.store.get_person(child_id)["motherId"], mother_id)

        # Reject setting the child itself as a partner in its own parent family.
        with self.assertRaises(ValueError):
            self.store.save_family(family["id"], {"partner1Id": child_id})

        # Assigning a partner to a sibling_group promotes it to a union.
        sib2_id = self.store.add_person({"firstName": "Eva", "lastName": "Svobodová"})
        sib1_id = self.store.add_person({"firstName": "Karel", "lastName": "Svoboda"})
        sib_family_id = self.store.create_family(kind="sibling_group")
        self.store.add_family_child(sib_family_id, sib1_id)
        self.store.add_family_child(sib_family_id, sib2_id)
        parent_id = self.store.add_person({"firstName": "Marie", "lastName": "Svobodová"})
        self.store.save_family(
            sib_family_id,
            {
                "partner1Id": parent_id,
                "partner1Role": "mother",
                "unionType": "unmarried",
            },
        )
        updated = next(f for f in self.store.list_families() if f["id"] == sib_family_id)
        self.assertEqual(updated["kind"], "union")
        self.assertEqual(updated["unionType"], "unmarried")

    def test_normalized_backup_round_trip_preserves_relationships_and_sources(self):
        father_id = self.store.add_person({"firstName": "Pavel", "gender": "male"})
        mother_id = self.store.add_person({"firstName": "Eva", "gender": "female"})
        child_id = self.store.add_person({"firstName": "Anna"})
        family_id = self.store.create_family(
            father_id, mother_id, "marriage", "father", "mother"
        )
        self.store.add_family_child(family_id, child_id, "adopted", is_primary=True)
        place_id = self.store.create_place("Praha")
        event_id = self.store.create_event(
            "marriage", family_id=family_id, place_id=place_id, date_text="1901"
        )
        source_id = self.store.create_source("Matrika oddaných", "SOA")
        self.store.create_citation(source_id, event_id, "fol. 12")

        backup = self.store.export_backup()
        restored = GenealogyStore(Path(self.temp_dir.name) / "restored.sqlite3")
        try:
            restored.import_backup(backup)

            self.assertEqual(restored.list_families()[0]["unionType"], "marriage")
            self.assertEqual(
                restored.list_families()[0]["children"][0]["relationshipType"],
                "adopted",
            )
            self.assertEqual(restored.list_places()[0]["name"], "Praha")
            self.assertEqual(restored.list_sources()[0]["archive"], "SOA")
            self.assertEqual(restored.list_citations()[0]["pageFolio"], "fol. 12")
        finally:
            restored.close()

    def test_photo_is_stored_once_and_backup_can_include_or_omit_images(self):
        first_id = self.store.add_person({"firstName": "Anna"})
        second_id = self.store.add_person({"firstName": "Jan"})
        image_data = _sample_photo()
        photo_id = self.store.add_photo("rodina.jpg", image_data, "image/jpeg")
        duplicate_id = self.store.add_photo("kopie.jpg", image_data, "image/jpeg")
        self.store.set_photo_person(photo_id, first_id, 0.1, 0.2, 0.3, 0.5)
        self.store.set_photo_person(photo_id, second_id, 0.6, 0.2, 0.8, 0.5)

        self.assertEqual(photo_id, duplicate_id)
        self.assertEqual(len(self.store.list_photos()), 1)
        self.assertNotIn("imageData", self.store.list_photos()[0])
        self.assertEqual(len(self.store.get_photo(photo_id)["people"]), 2)
        person_photos = self.store.list_person_photos(first_id)
        self.assertEqual(len(person_photos), 1)
        self.assertEqual(person_photos[0]["id"], photo_id)
        self.assertEqual(self.store.get_photo(person_photos[0]["id"])["imageData"], image_data)
        self.assertEqual(
            (person_photos[0]["x1"], person_photos[0]["y1"],
             person_photos[0]["x2"], person_photos[0]["y2"]),
            (0.1, 0.2, 0.3, 0.5),
        )

        with_photos = self.store.export_backup()
        self.assertEqual(len(with_photos["photos"]), 1)
        self.assertEqual(len(with_photos["photoPeople"]), 2)

        without_photos = self.store.export_backup(include_photos=False)
        self.assertEqual(without_photos["photos"], [])
        self.assertEqual(without_photos["photoPeople"], [])

        restored = GenealogyStore(Path(self.temp_dir.name) / "restored.sqlite3")
        try:
            restored.import_backup(with_photos)
            imported = restored.get_photo(photo_id)
            self.assertEqual(imported["imageData"], image_data)
            self.assertEqual(len(imported["people"]), 2)
            restored.import_backup(without_photos)
            self.assertEqual(restored.list_photos(), [])
        finally:
            restored.close()

    def test_legacy_photo_backup_is_normalized_and_invalid_face_boxes_are_rejected(self):
        person_id = self.store.add_person({"firstName": "Eva"})
        legacy_photo_bytes = _sample_photo()
        photo_data = base64.b64encode(legacy_photo_bytes).decode("ascii")
        self.store.import_backup(
            {
                "people": {person_id: {"id": person_id, "firstName": "Eva"}},
                "photos": [
                    {
                        "id": "old-photo",
                        "title": "Rodinná fotografie",
                        "dataUrl": f"data:image/jpeg;base64,{photo_data}",
                        "tags": [{"personId": person_id, "x": 50, "y": 45}],
                    }
                ],
            }
        )

        photo = self.store.get_photo("old-photo")
        self.assertEqual(photo["imageData"], legacy_photo_bytes)
        self.assertEqual(photo["people"][0]["personId"], person_id)

        with self.assertRaisesRegex(
            ValueError,
            re.escape(t("Person tag on photo references invalid data.")),
        ):
            self.store.import_backup(
                {
                    "people": {person_id: {"id": person_id, "firstName": "Eva"}},
                    "photos": [
                        {
                            "id": "invalid-photo",
                            "mimeType": "image/jpeg",
                            "imageDataBase64": photo_data,
                        }
                    ],
                    "photoPeople": [
                        {
                            "photoId": "invalid-photo",
                            "personId": person_id,
                            "x1": 0.8,
                            "y1": 0.2,
                            "x2": 0.1,
                            "y2": 0.6,
                        }
                    ],
                }
            )
        self.assertEqual(self.store.get_photo("old-photo")["imageData"], legacy_photo_bytes)

    def test_existing_database_photos_and_avatars_migrate_once(self):
        person_id = self.store.add_person({"firstName": "Eva"})
        photo_bytes = _sample_photo()
        avatar_bytes = _sample_photo((20, 100, 160))
        encoded_photo = base64.b64encode(photo_bytes).decode("ascii")
        encoded_avatar = base64.b64encode(avatar_bytes).decode("ascii")
        legacy_photo_data = f"data:image/jpeg;base64,{encoded_photo[:24]}\n{encoded_photo[24:]}"
        self.store._set_metadata(
            "photos",
            json.dumps(
                [
                    {
                        "id": "legacy-photo",
                        "title": "Rodinná fotografie",
                        "dataUrl": legacy_photo_data,
                        "tags": [{"personId": person_id, "x": 50, "y": 45}],
                    }
                ]
            ),
        )
        self.store._set_metadata("photos_normalized", "")
        self.store.connection.execute(
            "UPDATE persons SET avatar = ? WHERE id = ?",
            (f"data:image/jpeg;base64,{encoded_avatar}", person_id),
        )

        self.store._migrate_legacy_photos()
        self.store._migrate_legacy_photos()

        self.assertEqual(len(self.store.list_photos()), 2)
        self.assertEqual(
            self.store.connection.execute("SELECT COUNT(*) FROM photo_people").fetchone()[0],
            2,
        )
        self.assertEqual(self.store._get_metadata("photos"), "[]")
        self.assertEqual(
            self.store.connection.execute(
                "SELECT avatar FROM persons WHERE id = ?", (person_id,)
            ).fetchone()[0],
            None,
        )

    def test_legacy_database_migrates_without_losing_people_or_events(self):
        path = Path(self.temp_dir.name) / "legacy.sqlite3"
        legacy = sqlite3.connect(path)
        legacy.executescript(
            """
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO metadata VALUES ('title', 'Starý rodokmen');
            INSERT INTO metadata VALUES ('root_id', 'child');
            INSERT INTO metadata VALUES ('photos', '[]');
            CREATE TABLE people (
                id TEXT PRIMARY KEY, first_name TEXT NOT NULL DEFAULT '',
                last_name TEXT NOT NULL DEFAULT '', maiden_name TEXT NOT NULL DEFAULT '',
                spouse TEXT NOT NULL DEFAULT '', birth TEXT NOT NULL DEFAULT '',
                death TEXT NOT NULL DEFAULT '', place TEXT NOT NULL DEFAULT '',
                occupation TEXT NOT NULL DEFAULT '', lineage TEXT NOT NULL DEFAULT 'other',
                notes TEXT NOT NULL DEFAULT '',
                father_id TEXT REFERENCES people(id) ON DELETE SET NULL,
                mother_id TEXT REFERENCES people(id) ON DELETE SET NULL,
                sibling_of TEXT REFERENCES people(id) ON DELETE SET NULL,
                avatar TEXT, gender TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE sibling_links (
                person_a TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
                person_b TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
                PRIMARY KEY (person_a, person_b), CHECK (person_a < person_b)
            );
            INSERT INTO people (id, first_name, last_name) VALUES ('father', 'Jan', 'Novák');
            INSERT INTO people (id, first_name, last_name) VALUES ('mother', 'Anna', 'Nováková');
            INSERT INTO people (
                id, first_name, last_name, birth, place, occupation, father_id, mother_id
            ) VALUES ('child', 'Eva', 'Nováková', '1901', 'Praha', 'učitelka', 'father', 'mother');
            """
        )
        legacy.commit()
        legacy.close()

        migrated = GenealogyStore(path)
        try:
            child = migrated.get_person("child")
            self.assertEqual(migrated.title, "Starý rodokmen")
            self.assertEqual(child["birth"], "1901")
            self.assertEqual(child["place"], "Praha")
            self.assertEqual(child["occupation"], "učitelka")
            self.assertEqual(child["fatherId"], "father")
            self.assertEqual(child["motherId"], "mother")
            family = migrated.list_families()[0]
            self.assertEqual(family["unionType"], "unknown")
            self.assertEqual(
                migrated.connection.execute("PRAGMA foreign_key_check").fetchall(),
                [],
            )
            table_names = {
                row[0]
                for row in migrated.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertIn("persons", table_names)
            self.assertIn("events", table_names)
            self.assertNotIn("people", table_names)
        finally:
            migrated.close()

    def test_add_shared_child_links_new_person_to_both_parents_in_union(self):
        father_id = self.store.add_person(
            {"firstName": "Petr", "lastName": "Novák", "gender": "male", "lineage": "dobiasovsky"}
        )
        mother_id = self.store.add_person(
            {"firstName": "Sylva", "lastName": "Nováková", "gender": "female", "lineage": "other"}
        )
        family_id = self.store.create_family(
            partner1_id=father_id,
            partner2_id=mother_id,
            union_type="marriage",
            partner1_role="father",
            partner2_role="mother",
        )
        child_id = self.store.add_shared_child(
            family_id,
            relationship_type="biological",
            person_values={"firstName": "Jana"},
        )
        child = self.store.get_person(child_id)
        self.assertIsNotNone(child)
        assert child is not None
        self.assertEqual(child["firstName"], "Jana")
        self.assertEqual(child["fatherId"], father_id)
        self.assertEqual(child["motherId"], mother_id)
        self.assertEqual(child["lineage"], "dobiasovsky")

        families = self.store.list_families()
        self.assertEqual(len(families), 1)
        self.assertEqual(families[0]["id"], family_id)
        self.assertEqual(
            families[0]["children"],
            [
                {
                    "childId": child_id,
                    "relationshipType": "biological",
                    "isPrimary": True,
                }
            ],
        )

        # Sibling-only group keeps isPrimary=False and no parents.
        sib_a = self.store.add_person({"firstName": "A"})
        sib_b = self.store.add_relative(sib_a, "sibling")
        sib_group = next(
            f for f in self.store.list_families() if f["kind"] == "sibling_group"
        )
        sib_c = self.store.add_shared_child(sib_group["id"], relationship_type="unknown")
        sib_c_person = self.store.get_person(sib_c)
        assert sib_c_person is not None
        self.assertIsNone(sib_c_person["fatherId"])
        self.assertIsNone(sib_c_person["motherId"])
        updated_group = next(
            f for f in self.store.list_families() if f["id"] == sib_group["id"]
        )
        self.assertEqual(
            {c["childId"] for c in updated_group["children"]},
            {sib_a, sib_b, sib_c},
        )
        self.assertFalse(
            next(c for c in updated_group["children"] if c["childId"] == sib_c)["isPrimary"]
        )

        with self.assertRaises(ValueError):
            self.store.add_shared_child("missing-family")
        with self.assertRaises(ValueError):
            self.store.add_shared_child(family_id, relationship_type="invalid")

    def test_compute_partner_badges_covers_unions_dedupes_and_skips_non_pairs(self):
        people = [
            {"id": "a", "firstName": "Jan"},
            {"id": "b", "firstName": "Jana"},
            {"id": "c", "firstName": "Eva"},
            {"id": "d", "firstName": "Petr"},
            {"id": "e", "firstName": "Solo"},
        ]
        families = [
            # Duplicate union for (a, b): marriage should win over unknown.
            {
                "id": "f0",
                "kind": "union",
                "partner1Id": "a",
                "partner2Id": "b",
                "unionType": "unknown",
                "children": [],
            },
            {
                "id": "f1",
                "kind": "union",
                "partner1Id": "a",
                "partner2Id": "b",
                "unionType": "marriage",
                "children": [],
            },
            # Second partner for a.
            {
                "id": "f2",
                "kind": "union",
                "partner1Id": "a",
                "partner2Id": "c",
                "unionType": "partnership",
                "children": [],
            },
            # Single parent without a second partner -> no badge.
            {
                "id": "f3",
                "kind": "union",
                "partner1Id": "e",
                "partner2Id": None,
                "unionType": "unknown",
                "children": [{"childId": "d"}],
            },
            # Sibling group -> no badge.
            {
                "id": "f4",
                "kind": "sibling_group",
                "partner1Id": None,
                "partner2Id": None,
                "unionType": "unknown",
                "children": [{"childId": "d"}, {"childId": "e"}],
            },
        ]

        badges = compute_partner_badges(people, families)
        self.assertEqual(badges["a"], [("b", "marriage"), ("c", "partnership")])
        self.assertEqual(badges["b"], [("a", "marriage")])
        self.assertEqual(badges["c"], [("a", "partnership")])
        self.assertNotIn("d", badges)
        self.assertNotIn("e", badges)

    def test_database_health_check_and_repair_fixes_issues_with_backup(self):
        # Clean store has zero issues and repair creates no unnecessary backup.
        father_id = self.store.add_person({"firstName": "Jan", "lastName": "Novák", "gender": "male"})
        mother_id = self.store.add_person({"firstName": "Anna", "lastName": "Nováková", "gender": "female"})
        child1_id = self.store.add_person({"firstName": "Petr", "lastName": "Novák", "gender": "male"})
        child2_id = self.store.add_person({"firstName": "Eva", "lastName": "Nováková", "gender": "female"})
        self.store.set_root(child1_id)
        self.assertEqual(self.store.check_database_health(), [])
        noop = self.store.repair_database(create_backup=True)
        self.assertIsNone(noop["backup_path"])
        self.assertEqual(noop["fixed"], [])

        # Inject every auto-fixable inconsistency directly via SQL.
        conn = self.store.connection
        conn.execute("PRAGMA foreign_keys = OFF")
        with conn:
            # 1. Invalid root_id.
            conn.execute("UPDATE metadata SET value = 'missing-root' WHERE key = 'root_id'")
            # 2. Empty unused family.
            conn.execute(
                "INSERT INTO families (id, partner1_id, partner2_id, union_type, kind) "
                "VALUES ('fam-empty', NULL, NULL, 'unknown', 'union')"
            )
            # 3. Single-person sibling group.
            conn.execute(
                "INSERT INTO families (id, partner1_id, partner2_id, union_type, kind) "
                "VALUES ('fam-single-sib', NULL, NULL, 'unknown', 'sibling_group')"
            )
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) "
                "VALUES ('fam-single-sib', ?, 'unknown', 0)",
                (child2_id,),
            )
            # 4. Unknown lineage on a person.
            conn.execute(
                "UPDATE persons SET lineage = 'deleted-lineage' WHERE id = ?",
                (child2_id,),
            )
            # 5. Duplicate unions for the same couple, each holding different children + an event.
            conn.execute(
                "INSERT INTO families (id, partner1_id, partner2_id, union_type, partner1_role, partner2_role, kind) "
                "VALUES ('fam-dup-unknown', ?, ?, 'unknown', 'father', 'mother', 'union')",
                (father_id, mother_id),
            )
            conn.execute(
                "INSERT INTO families (id, partner1_id, partner2_id, union_type, partner1_role, partner2_role, kind) "
                "VALUES ('fam-dup-marriage', ?, ?, 'marriage', 'father', 'mother', 'union')",
                (mother_id, father_id),
            )
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) "
                "VALUES ('fam-dup-unknown', ?, 'biological', 1)",
                (child1_id,),
            )
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) "
                "VALUES ('fam-dup-marriage', ?, 'biological', 1)",
                (child1_id,),
            )
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) "
                "VALUES ('fam-dup-unknown', ?, 'biological', 1)",
                (child2_id,),
            )
            conn.execute(
                "INSERT INTO events (id, event_type, family_id, date_text, description) "
                "VALUES ('ev-marriage', 'marriage', 'fam-dup-unknown', '1980', 'Church')"
            )
            # 6. Broken foreign key row.
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) "
                "VALUES ('fam-dup-marriage', 'ghost-child', 'biological', 0)"
            )
        conn.execute("PRAGMA foreign_keys = ON")

        before_issues = self.store.check_database_health()
        before_by_code = {item["code"]: item for item in before_issues}
        self.assertTrue(
            {
                "foreign_key",
                "invalid_root",
                "empty_family",
                "singleton_sibling_group",
                "unknown_lineage",
                "multiple_primary_families",
                "duplicate_union",
            }.issubset(before_by_code)
        )
        # Every issue must include a human explanation and concrete affected item details.
        for issue in before_issues:
            self.assertTrue(issue.get("description"))
            self.assertTrue(issue.get("items"))
        self.assertTrue(
            any("Eva Nováková" in line for line in before_by_code["singleton_sibling_group"]["items"])
        )
        self.assertTrue(
            any("Jan Novák" in line and "Anna Nováková" in line for line in before_by_code["duplicate_union"]["items"])
        )

        result = self.store.repair_database(create_backup=True)
        self.assertIsNotNone(result["backup_path"])
        assert result["backup_path"] is not None
        self.assertTrue(result["backup_path"].is_file())
        self.assertEqual(result["remaining"], [])
        self.assertEqual(self.store.check_database_health(), [])

        # Verify zero user data lost: both children and the union event survived merge into marriage union.
        families = self.store.list_families()
        self.assertEqual(len(families), 1)
        self.assertEqual(families[0]["id"], "fam-dup-marriage")
        self.assertEqual(families[0]["unionType"], "marriage")
        self.assertEqual(
            {ch["childId"] for ch in families[0]["children"]},
            {child1_id, child2_id},
        )
        ev = self.store.connection.execute(
            "SELECT family_id, date_text FROM events WHERE id = 'ev-marriage'"
        ).fetchone()
        self.assertIsNotNone(ev)
        self.assertEqual(ev["family_id"], "fam-dup-marriage")
        self.assertEqual(ev["date_text"], "1980")

        # Root is valid and unknown lineage fell back to 'other'.
        self.assertIsNotNone(self.store.get_person(self.store.root_id or ""))
        self.assertEqual(self.store.get_person(child2_id)["lineage"], "other")

    def test_ancestry_cycle_is_reported_as_manual_and_recovery_rebuilds_database(self):
        p1 = self.store.add_person({"firstName": "A"})
        p2 = self.store.add_person({"firstName": "B"})
        self.store.set_root(p1)
        conn = self.store.connection
        with conn:
            conn.execute(
                "INSERT INTO families (id, partner1_id, union_type, kind) VALUES ('f1', ?, 'unknown', 'union')",
                (p1,),
            )
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) VALUES ('f1', ?, 'biological', 1)",
                (p2,),
            )
            conn.execute(
                "INSERT INTO families (id, partner1_id, union_type, kind) VALUES ('f2', ?, 'unknown', 'union')",
                (p2,),
            )
            conn.execute(
                "INSERT INTO family_children (family_id, child_id, relationship_type, is_primary) VALUES ('f2', ?, 'biological', 1)",
                (p1,),
            )
        issues = self.store.check_database_health()
        cycle_issue = next((i for i in issues if i["code"] == "ancestry_cycle"), None)
        self.assertIsNotNone(cycle_issue)
        assert cycle_issue is not None
        self.assertFalse(cycle_issue["auto_fixable"])
        self.assertEqual(cycle_issue["severity"], "error")

        # Recovery rebuilds a file cleanly while creating a .bak copy of the original.
        db_path = self.store.path
        self.store.close()
        rec = GenealogyStore.recover_corrupted_database(db_path, create_backup=True)
        self.assertIsNotNone(rec["backup_path"])
        self.assertTrue(rec["backup_path"].is_file())
        self.assertEqual(rec["recovered_people"], 2)
        self.store = GenealogyStore(db_path)
        self.assertEqual(self.store.count(), 2)


if __name__ == "__main__":
    unittest.main()
