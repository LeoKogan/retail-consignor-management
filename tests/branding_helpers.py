import importlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "retail_consignor_management"


def seed_data():
	return json.loads((APP / "migration_data/branding.json").read_text())


def seed_existing_branding(store):
	"""Represent a site that was upgraded from the previous, fixed branding."""
	seed = seed_data()
	for field, value in seed["settings"].items():
		store.singles[("Consignor Settings", field)] = value
	for index, row in enumerate(seed["store_locations"], 1):
		store.add(
			"Consignor Store Location",
			parent="Consignor Settings",
			parenttype="Consignor Settings",
			parentfield="store_locations",
			idx=index,
			location_name=row["location_name"],
			location_code=row["location_code"],
			location_address=row["location_address"],
			footer_order=row["footer_order"],
		)


def ensure_seeded(test):
	if not test.s.singles.get(("Consignor Settings", "site_brand_name")):
		seed_existing_branding(test.s)
	return importlib.import_module("retail_consignor_management.branding").get_branding()
