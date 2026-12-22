from io import BytesIO
import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from i18n import t
from pdf_export import (
    export_graph_pdf,
    export_people_profiles_pdf,
    filter_graph_for_export,
)


class GraphPdfExportTests(unittest.TestCase):
    def test_exports_czech_names_and_full_graph_to_single_a0_page(self):
        people = [
            {
                "id": "child",
                "firstName": "Jiří",
                "lastName": "Černý",
                "birth": "1902",
                "place": "Říčany",
                "fatherId": "father",
                "motherId": "mother",
            },
            {"id": "father", "firstName": "Václav", "siblingIds": []},
            {"id": "mother", "firstName": "Anežka", "siblingIds": []},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rodokmen.pdf"

            families = [
                {
                    "partner1Id": "father",
                    "partner2Id": "mother",
                    "unionType": "marriage",
                    "children": [
                        {
                            "childId": "child",
                            "relationshipType": "biological",
                            "isPrimary": True,
                        }
                    ],
                }
            ]
            export_graph_pdf(
                path, "Rodokmen Jiřího Černého", people, "child", families
            )

            pdf_data = path.read_bytes()

        self.assertTrue(pdf_data.startswith(b"%PDF-"))
        self.assertEqual(len(re.findall(rb"/Type\s+/Page\b", pdf_data)), 1)
        media_box = re.search(
            rb"/MediaBox\s+\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]",
            pdf_data,
        )
        self.assertIsNotNone(media_box)
        page_width, page_height = (float(value) for value in media_box.groups())
        self.assertGreater(page_width, page_height)
        self.assertAlmostEqual(page_width, 3370.394, places=2)
        self.assertAlmostEqual(page_height, 2383.937, places=2)

    def test_empty_graph_cannot_be_exported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rodokmen.pdf"

            with self.assertRaisesRegex(ValueError, re.escape(t("An empty family tree cannot be exported."))):
                export_graph_pdf(path, "Family Tree", [], None)

            self.assertFalse(path.exists())

    def test_filter_graph_for_export_applies_siblings_side_branches_and_lineages(self):
        people = [
            {"id": "root", "lineage": "alpha"},
            {"id": "father", "lineage": "alpha"},
            {"id": "mother", "lineage": "beta"},
            {"id": "sibling", "lineage": "alpha"},
            {"id": "nephew", "lineage": "alpha"},
        ]
        families = [
            {
                "id": "f_parents",
                "partner1Id": "father",
                "partner2Id": "mother",
                "children": [{"childId": "root"}, {"childId": "sibling"}],
            },
            {
                "id": "f_sib",
                "partner1Id": "sibling",
                "partner2Id": None,
                "children": [{"childId": "nephew"}],
            },
        ]
        core_people, _ = filter_graph_for_export(
            people, families, "root", show_siblings=False, show_side_branches=False
        )
        self.assertEqual({p["id"] for p in core_people}, {"root", "father", "mother"})

        with_sib, _ = filter_graph_for_export(
            people, families, "root", show_siblings=True, show_side_branches=False
        )
        self.assertEqual(
            {p["id"] for p in with_sib}, {"root", "father", "mother", "sibling"}
        )

        with_side_no_beta, _ = filter_graph_for_export(
            people,
            families,
            "root",
            show_siblings=True,
            show_side_branches=True,
            hidden_lineages={"beta"},
        )
        self.assertEqual(
            {p["id"] for p in with_side_no_beta},
            {"root", "father", "sibling", "nephew"},
        )

    def test_exports_one_a4_page_per_selected_person_with_photos_and_details(self):
        img_buf = BytesIO()
        Image.new("RGB", (120, 90), (80, 120, 160)).save(img_buf, format="PNG")
        photo_bytes = img_buf.getvalue()

        people = [
            {
                "id": "p1",
                "firstName": "Marie",
                "lastName": "Dobiášovská",
                "maidenName": "Březinová",
                "gender": "female",
                "birth": "12. 4. 1874",
                "death": "1951",
                "place": "Kladno",
                "occupation": "švadlena",
                "notes": "Poznámka s českou diakritikou: ěščřžýáíéůúďťň.",
                "lineage": "brezina",
                "fatherId": "p2",
                "motherId": None,
                "siblingIds": [],
            },
            {
                "id": "p2",
                "firstName": "František",
                "lastName": "Březina",
                "gender": "male",
                "birth": "1845",
                "lineage": "brezina",
                "fatherId": None,
                "motherId": None,
                "siblingIds": [],
            },
        ]
        families = [
            {
                "id": "f1",
                "partner1Id": "p2",
                "partner2Id": None,
                "unionType": "marriage",
                "children": [{"childId": "p1", "relationshipType": "biological", "isPrimary": True}],
            }
        ]
        photos_by_person = {
            "p1": [
                {
                    "id": "ph1",
                    "filename": "marie.png",
                    "title": "Portrét Marie",
                    "year": "1920",
                    "x1": 0.1,
                    "y1": 0.1,
                    "x2": 0.9,
                    "y2": 0.9,
                    "imageData": photo_bytes,
                }
            ],
            "p2": [],
        }
        events_by_person = {
            "p1": [
                {
                    "eventType": "baptism",
                    "dateText": "14. 4. 1874",
                    "placeName": "Kladno",
                    "description": "Kostel Nanebevzetí Panny Marie",
                }
            ],
            "p2": [],
        }

        with tempfile.TemporaryDirectory() as directory:
            out_path = Path(directory) / "profily.pdf"
            export_people_profiles_pdf(
                out_path,
                "Rodokmen rodu Dobiášovský & Březina",
                people,
                people,
                families,
                lineage_labels={"brezina": "Březina"},
                lineage_colors={"brezina": "#3b6ea5"},
                photos_by_person=photos_by_person,
                events_by_person=events_by_person,
            )
            pdf_data = out_path.read_bytes()

            empty_path = Path(directory) / "empty.pdf"
            with self.assertRaises(ValueError):
                export_people_profiles_pdf(empty_path, "Empty", [], people)
            self.assertFalse(empty_path.exists())

        self.assertTrue(pdf_data.startswith(b"%PDF-"))
        self.assertEqual(len(re.findall(rb"/Type\s+/Page\b", pdf_data)), 2)
        media_box = re.search(
            rb"/MediaBox\s+\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]",
            pdf_data,
        )
        self.assertIsNotNone(media_box)
        page_w, page_h = (float(v) for v in media_box.groups())
        self.assertAlmostEqual(page_w, 595.276, places=1)
        self.assertAlmostEqual(page_h, 841.89, places=1)


if __name__ == "__main__":
    unittest.main()
