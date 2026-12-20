"""OCR text matching (find_text) on a prepared OCR result: no OCR engine needed."""

import unittest

from deskctl import ocr
from deskctl._text import normalize_text


def _line(words, top):
    boxes, x = [], 100
    for word in words:
        boxes.append({"text": word, "box": [x, top, 10 * len(word), 18]})
        x += 10 * len(word) + 8
    left = boxes[0]["box"][0]
    right = boxes[-1]["box"][0] + boxes[-1]["box"][2]
    return {"text": " ".join(words), "box": [left, top, right - left, 18], "words": boxes}


RESULT = {
    "region": [0, 0, 800, 300],
    "lang": "es-ES",
    "text": "",
    "lines": [
        _line(["Archivo", "Edición", "Ver"], 10),
        _line(["Guardar", "como...", "Guardar"], 50),
        _line(["Configuración", "avanzada"], 90),
    ],
}


class NormalizeTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_text("  Configuración\tAVANZADA "), "configuracion avanzada")
        self.assertEqual(normalize_text("Ñandú"), "nandu")


class FindTextTest(unittest.TestCase):
    def find(self, query, **kwargs):
        return ocr.find_text(query, ocr_result=RESULT, **kwargs)

    def test_case_and_accents_ignored(self):
        found = self.find("edicion")
        self.assertEqual([m["text"] for m in found], ["Edición"])
        self.assertEqual(found[0]["box"], RESULT["lines"][0]["words"][1]["box"])

    def test_every_occurrence_in_reading_order(self):
        found = self.find("guardar")
        self.assertEqual(len(found), 2)
        self.assertLess(found[0]["box"][0], found[1]["box"][0])

    def test_inside_a_word(self):
        self.assertEqual([m["text"] for m in self.find("guard")], ["Guardar", "Guardar"])

    def test_phrase_box_is_union(self):
        found = self.find("configuracion avanzada")
        self.assertEqual(len(found), 1)
        words = RESULT["lines"][2]["words"]
        left = words[0]["box"][0]
        right = words[1]["box"][0] + words[1]["box"][2]
        self.assertEqual(found[0]["box"], [left, 90, right - left, 18])
        self.assertEqual(found[0]["center"], [left + (right - left) // 2, 99])

    def test_exact_whole_words(self):
        self.assertEqual(len(self.find("Guardar", exact=True)), 2)
        self.assertEqual(self.find("Guard", exact=True), [])
        self.assertEqual(self.find("guardar", exact=True), [])  # case counts
        self.assertEqual(len(self.find("Guardar como...", exact=True)), 1)

    def test_not_found_and_empty(self):
        self.assertEqual(self.find("imprimir"), [])
        with self.assertRaises(ValueError):
            self.find("   ")


if __name__ == "__main__":
    unittest.main()
