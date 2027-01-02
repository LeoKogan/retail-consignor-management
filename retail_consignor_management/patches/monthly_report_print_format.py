import frappe


def execute():
	from retail_consignor_management.report_stock import DOCTYPE, PRINT_FORMAT

	for name in frappe.get_all(
		"Property Setter",
		filters={"doc_type": DOCTYPE, "property": "default_print_format"},
		pluck="name",
		limit_page_length=0,
	):
		frappe.db.set_value("Property Setter", name, "value", PRINT_FORMAT)
	frappe.clear_cache(doctype=DOCTYPE)
