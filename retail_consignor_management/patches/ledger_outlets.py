import frappe


def execute():
	"""Give earlier ledger entries the outlet of the document they came from."""
	sources = {"Consignor Dropoff": "custom_target_warehouse", "Consignor Adjustment": "custom_source_warehouse"}
	for doctype, field in sources.items():
		if not frappe.db.has_column(doctype, field):
			continue
		for entry in _entries(doctype):
			_set(entry.name, frappe.db.get_value(doctype, entry.reference_name, field))
	for doctype in ("POS Invoice", "Sales Invoice"):
		for entry in _entries(doctype):
			warehouses = set(
				frappe.get_all(
					f"{doctype} Item", filters={"parent": entry.reference_name, "parenttype": doctype}, pluck="warehouse"
				)
			)
			if len(warehouses) == 1:
				_set(entry.name, warehouses.pop())


def _entries(doctype):
	return frappe.get_all(
		"Consignor Ledger Entry",
		filters={"reference_doctype": doctype, "outlet": ["is", "not set"]},
		fields=["name", "reference_name"],
		limit_page_length=0,
	)


def _set(entry, warehouse):
	if warehouse:
		frappe.db.set_value("Consignor Ledger Entry", entry, "outlet", warehouse, update_modified=False)
