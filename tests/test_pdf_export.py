import re
import tempfile
import unittest
from pathlib import Path

from i18n import t
from pdf_export import export_graph_pdf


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


if __name__ == "__main__":
    unittest.main()
