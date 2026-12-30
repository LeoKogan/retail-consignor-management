"""Visible labels for consignor stock movements, without renaming DocTypes."""

import csv
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "retail_consignor_management"
DOCTYPE = APP / "retail_consignor_management" / "doctype"

# Phrases users used to see that can be confused with store stock movements.
OLD_VISIBLE = (
	"Stock Drop-off",
	"Stock Drop-offs",
	"Stock Dropoff",
	"Stock drop-off",
	"Stock drop-offs",
	"stock drop-off",
	"stock drop-offs",
	"Stock Return",
	"Stock Returns",
	"Stock return",
	"Stock returns",
	"stock return",
	"stock returns",
)

SKIP_SUFFIXES = {".pyc", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ttf", ".woff", ".woff2"}
SKIP_PARTS = {".git", "__pycache__", "node_modules"}


def _read(path: Path) -> str:
	return path.read_text(encoding="utf-8")


class ConsignorStockLabelTests(unittest.TestCase):
	def test_doctype_names_are_unchanged(self):
		dropoff = json.loads(_read(DOCTYPE / "consignor_dropoff" / "consignor_dropoff.json"))
		ret = json.loads(_read(DOCTYPE / "consignor_return" / "consignor_return.json"))
		self.assertEqual(dropoff["name"], "Consignor Dropoff")
		self.assertEqual(ret["name"], "Consignor Return")
		self.assertEqual(
			{f["fieldname"] for f in dropoff["fields"]},
			set(dropoff["field_order"]),
		)
		self.assertIn("return_date", {f["fieldname"] for f in ret["fields"]})
		self.assertEqual(
			next(f["label"] for f in ret["fields"] if f["fieldname"] == "return_date"),
			"Consignor Stock Return Date",
		)

	def test_desk_translations_use_consignor_stock_names(self):
		rows = list(csv.reader(_read(APP / "translations" / "en.csv").splitlines()))
		mapped = {row[0]: row[1] for row in rows if len(row) >= 2}
		self.assertEqual(mapped["Consignor Dropoff"], "Consignor Stock Drop-off")
		self.assertEqual(mapped["Consignor Return"], "Consignor Stock Return")
		self.assertEqual(mapped["Pending Dropoffs"], "Pending Consignor Stock Drop-offs")
		self.assertEqual(mapped["Dropoffs by Status"], "Consignor Stock Drop-offs by Status")
		self.assertEqual(mapped["Drop-off"], "Consignor Stock Drop-off")
		self.assertEqual(mapped["Return"], "Consignor Stock Return")
		for source, shown in mapped.items():
			self.assertNotIn(shown, ("Stock Drop-off", "Stock Return", "Stock Drop-offs", "Stock Returns"))
			self.assertFalse(shown.startswith("Consignor Consignor"), shown)

	def test_workspace_sidebar_and_portal_menu_labels(self):
		workspace = json.loads(_read(APP / "retail_consignor_management" / "workspace" / "consignor" / "consignor.json"))
		links = {link.get("link_to"): link.get("label") for link in workspace["links"] if link.get("link_to")}
		self.assertEqual(links["Consignor Dropoff"], "Consignor Stock Drop-off")
		self.assertEqual(links["Consignor Return"], "Consignor Stock Return")
		self.assertEqual(workspace["charts"][2]["chart_name"], "Dropoffs by Status")
		self.assertEqual(workspace["charts"][2]["label"], "Consignor Stock Drop-offs by Status")
		self.assertEqual(workspace["number_cards"][3]["number_card_name"], "Pending Dropoffs")
		self.assertEqual(workspace["number_cards"][3]["label"], "Pending Consignor Stock Drop-offs")

		sidebar = json.loads(_read(APP / "retail_consignor_management" / "sidebar" / "consignment" / "consignment.json"))
		labels = {item.get("link_to"): item.get("label") for item in sidebar["items"] if item.get("link_to")}
		self.assertEqual(labels["Consignor Dropoff"], "Consignor Stock Drop-offs")
		self.assertEqual(labels["Consignor Return"], "Consignor Stock Returns")

		menu = _read(APP / "menu.py")
		self.assertIn('("Consignor Stock Drop-offs", "/consignor-dropoff", True)', menu)
		self.assertIn('("Consignor Stock Returns", "/consignor-return", True)', menu)
		self.assertNotIn("Stock drop-offs", menu)
		self.assertNotIn("Stock returns", menu)

	def test_portal_headings_and_page_titles(self):
		drop_html = _read(APP / "www" / "consignor_dropoff.html")
		return_html = _read(APP / "www" / "consignor_return.html")
		home_html = _read(APP / "www" / "consignor" / "home.html")
		self.assertIn("<h2>Consignor Stock Drop-off</h2>", drop_html)
		self.assertIn("<h2>Consignor Stock Drop-offs</h2>", drop_html)
		self.assertIn("<h2>Consignor Stock Return</h2>", return_html)
		self.assertIn("<h2>Consignor Stock Returns</h2>", return_html)
		self.assertIn("Consignor Stock Drop-offs", home_html)
		self.assertIn("Consignor Stock Returns", home_html)
		self.assertIn('context.title = "Consignor Stock Drop-offs"', _read(APP / "www" / "consignor_dropoff.py"))
		self.assertIn('context.title = "Consignor Stock Returns"', _read(APP / "www" / "consignor_return.py"))

	def test_no_unprefixed_stock_drop_off_or_stock_return_labels_remain(self):
		leftovers = []
		for path in ROOT.rglob("*"):
			if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
				continue
			if any(part in SKIP_PARTS for part in path.parts):
				continue
			if path.name == "test_consignor_stock_labels.py":
				continue
			try:
				text = path.read_text(encoding="utf-8")
			except UnicodeDecodeError:
				continue
			for phrase in OLD_VISIBLE:
				start = 0
				while True:
					idx = text.find(phrase, start)
					if idx < 0:
						break
					prefix = text[max(0, idx - 10) : idx]
					if not prefix.endswith("Consignor ") and not prefix.endswith("consignor "):
						rel = path.relative_to(ROOT).as_posix()
						leftovers.append(f"{rel}: {phrase}")
						break
					start = idx + len(phrase)
		self.assertEqual(leftovers, [])

	def test_sample_return_csv_uses_the_new_date_label(self):
		header = (ROOT / "sample_data" / "13_consignor_return.csv").read_text(encoding="utf-8").splitlines()[0]
		self.assertIn("Consignor Stock Return Date", header)
		self.assertNotIn(",Stock Return Date,", f",{header},")
