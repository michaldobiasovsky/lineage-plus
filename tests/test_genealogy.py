import tempfile
import unittest
from pathlib import Path
import sqlite3

from genealogy import (
    GenealogyStore,
    build_graph_layout,
    format_life_date,
    resolve_graph_genders,
)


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

        with self.assertRaisesRegex(ValueError, "cyklus"):
            self.store.save_person(father_id, {"fatherId": child_id})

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

        with self.assertRaisesRegex(ValueError, "Kořenová osoba"):
            self.store.import_backup(
                {"rootId": "missing", "people": {"person": {"id": "person"}}}
            )

        self.assertEqual(self.store.get_person(existing_id)["firstName"], "Ponechat")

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


if __name__ == "__main__":
    unittest.main()
