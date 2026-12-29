import frappe


def execute():
	"""Has Variants used to be a checkbox without options. Keep it only where ERPNext has a template to copy them from."""
	for product in frappe.get_all("Consignor Product", filters={"has_variants": 1}, fields=["name", "item"]):
		if frappe.db.exists("Consignor Product Option", {"parent": product.name}):
			continue
		attributes = (
			frappe.get_all("Item Variant Attribute", filters={"parent": product.item}, order_by="idx asc", pluck="attribute")
			if product.item and frappe.db.get_value("Item", product.item, "has_variants")
			else []
		)
		if not attributes:
			frappe.db.set_value("Consignor Product", product.name, "has_variants", 0, update_modified=False)
		for idx, attribute in enumerate(attributes, 1):
			frappe.get_doc(
				{
					"doctype": "Consignor Product Option",
					"parent": product.name,
					"parenttype": "Consignor Product",
					"parentfield": "variant_options",
					"idx": idx,
					"option_name": attribute,
				}
			).insert(ignore_permissions=True)
