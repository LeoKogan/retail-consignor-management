import frappe


def execute():
	"""Put each product's existing main picture first in its Photos table."""
	if not frappe.db.exists("DocType", "Consignor Product Photo"):
		return

	from retail_consignor_management.product_photos import ordered_photos

	by_parent = {}
	for row in frappe.get_all(
		"Consignor Product Photo",
		filters={"parenttype": "Consignor Product", "parentfield": "photos"},
		fields=["name", "parent", "image", "caption", "idx"],
		order_by="idx asc",
		limit_page_length=0,
	):
		by_parent.setdefault(row.parent, []).append(row)

	for product in frappe.get_all(
		"Consignor Product",
		fields=["name", "product_image"],
		limit_page_length=0,
	):
		rows = by_parent.get(product.name, [])
		photos = ordered_photos(product.product_image, rows)
		if not photos:
			continue
		main = photos[0]["image"]
		if not product.product_image:
			frappe.db.set_value("Consignor Product", product.name, "product_image", main, update_modified=False)

		existing = {}
		for row in rows:
			existing.setdefault(row.image, []).append(row)

		# Keep every existing row, including any old duplicates, so migration loses no data.
		idx = 0
		for photo in photos:
			matches = existing.pop(photo["image"], [])
			if matches:
				for row in matches:
					idx += 1
					if row.idx != idx:
						frappe.db.set_value("Consignor Product Photo", row.name, "idx", idx, update_modified=False)
			else:
				idx += 1
				frappe.get_doc(
					{
						"doctype": "Consignor Product Photo",
						"parent": product.name,
						"parenttype": "Consignor Product",
						"parentfield": "photos",
						"idx": idx,
						"image": photo["image"],
						"caption": photo.get("caption"),
					}
				).insert(ignore_permissions=True)
