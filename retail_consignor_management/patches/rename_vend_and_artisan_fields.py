import frappe

# (DocType, old fieldname, new fieldname) for fields that store data.
DATA_FIELD_RENAMES = (
	("Consignor Product", "vend_product_id", "external_product_id"),
	("Consignor Product", "consignor_vend_id", "consignor_external_id"),
	("Consignor Product", "vend_handle", "external_handle"),
	("Consignor Product", "brand_vend_id", "brand_external_id"),
	("Consignor Product", "sync_with_vend", "sync_with_external_pos"),
	("Consignor Product Sale", "vend_product_id", "external_product_id"),
	("Consignor Product Sale", "consignor_vend_id", "consignor_external_id"),
	("Consignor Product Sale", "outlet_vend_id", "outlet_external_id"),
	("Store Consignor", "consignor_vend_id", "consignor_external_id"),
	("Store Consignor", "active_vend", "active_external_pos"),
	("Store Consignor", "vend_supplier_link", "external_consignor_link"),
	("Store Consignor", "vend_product_supplier_link", "external_consignor_products_link"),
	("Consignor Sales Report", "total_payment_to_artisan", "total_payment_to_consignor"),
	("Consignor Sales Report", "artisan_payment_method", "consignor_payment_method"),
)

# Tab and section breaks have no database column; only their Property Setters need updating.
LAYOUT_FIELD_RENAMES = (
	("Consignor Product", "vend_integration_tab", "external_integration_tab"),
	("Consignor Product", "vend_syncronization_parameters_section", "external_synchronization_parameters_section"),
	("Consignor Product", "vend_synchronization_section", "external_synchronization_section"),
	("Store Consignor", "vend_integration_tab", "external_integration_tab"),
	("Store Consignor", "vend_integration_data_section", "external_integration_data_section"),
)


def execute():
	"""Rename the vend_* and artisan_* fieldnames to their external_* and consignor_* names.

	Runs before the DocTypes are synced, so the stored values move to the new columns
	before the sync would otherwise add the new columns empty. Safe to run again:
	a field whose old column is gone is left alone.
	"""
	for doctype, old, new in DATA_FIELD_RENAMES:
		rename_one(doctype, old, new)
	for doctype, old, new in LAYOUT_FIELD_RENAMES:
		if frappe.db.table_exists(doctype):
			update_property_setters(doctype, old, new)
			update_custom_field_references(doctype, old, new)


def rename_one(doctype, old, new):
	if not frappe.db.table_exists(doctype):
		return

	if frappe.db.has_column(doctype, old):
		custom_old = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": old}, "name")
		if custom_old and not frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": new}):
			# Added on this site as a Custom Field: rename the field with its column.
			frappe.db.set_value("Custom Field", custom_old, "fieldname", new, update_modified=False)

		if not frappe.db.has_column(doctype, new):
			if not custom_old:
				# Standard field: load the new DocType definition so the new column is created.
				frappe.reload_doc("retail_consignor_management", "doctype", frappe.scrub(doctype), force=True)
			if frappe.db.has_column(doctype, new) and not custom_old:
				from frappe.model.utils.rename_field import rename_field

				# Copies the values and updates Report Builder reports, list settings and Property Setters.
				rename_field(doctype, old, new)
			else:
				# Keep the data by renaming the column itself.
				frappe.db.rename_column(doctype, old, new)
		else:
			# Both columns exist, for example when the DocType was synced before this patch ran.
			# The old column holds the real values, so copy them across.
			frappe.db.sql(f"update `tab{doctype}` set `{new}` = `{old}`")
		frappe.clear_cache(doctype=doctype)

	update_property_setters(doctype, old, new)
	update_custom_field_references(doctype, old, new)
	update_depends_on(doctype, old, new)


def update_property_setters(doctype, old, new):
	"""Point Property Setters at the new fieldname, including the name Frappe builds from it."""
	for ps in frappe.get_all(
		"Property Setter", filters={"doc_type": doctype, "field_name": old}, fields=["name", "property"]
	):
		frappe.db.set_value("Property Setter", ps.name, "field_name", new, update_modified=False)
		new_name = f"{doctype}-{new}-{ps.property}"
		if ps.name == f"{doctype}-{old}-{ps.property}" and not frappe.db.exists("Property Setter", new_name):
			frappe.rename_doc("Property Setter", ps.name, new_name, force=True)

	# DocType-level settings such as search_fields or title_field can list the fieldname.
	for ps in frappe.get_all(
		"Property Setter",
		filters={
			"doc_type": doctype,
			"doctype_or_field": "DocType",
			"property": ["in", ["search_fields", "title_field", "sort_field"]],
		},
		fields=["name", "value"],
	):
		parts = [p.strip() for p in (ps.value or "").split(",")]
		if old in parts:
			value = ",".join(new if p == old else p for p in parts)
			frappe.db.set_value("Property Setter", ps.name, "value", value, update_modified=False)


def update_custom_field_references(doctype, old, new):
	"""Custom Fields placed after the renamed field, fetching through it, or shown depending on it."""
	frappe.db.set_value(
		"Custom Field", {"dt": doctype, "insert_after": old}, "insert_after", new, update_modified=False
	)
	for cf in frappe.get_all(
		"Custom Field",
		filters={"dt": doctype},
		or_filters={"fetch_from": ["like", f"{old}.%"], "depends_on": ["like", f"%{old}%"]},
		fields=["name", "fetch_from", "depends_on"],
	):
		if cf.fetch_from and cf.fetch_from.startswith(old + "."):
			frappe.db.set_value(
				"Custom Field", cf.name, "fetch_from", new + cf.fetch_from[len(old) :], update_modified=False
			)
		if cf.depends_on and old in cf.depends_on:
			frappe.db.set_value(
				"Custom Field", cf.name, "depends_on", replace_identifier(cf.depends_on, old, new), update_modified=False
			)


def update_depends_on(doctype, old, new):
	"""depends_on expressions stored in Property Setters, e.g. eval:doc.artisan_payment_method=='e-transfer'."""
	for ps in frappe.get_all(
		"Property Setter",
		filters={"doc_type": doctype, "property": ["in", ["depends_on", "mandatory_depends_on", "read_only_depends_on"]]},
		fields=["name", "value"],
	):
		if ps.value and old in ps.value:
			frappe.db.set_value(
				"Property Setter", ps.name, "value", replace_identifier(ps.value, old, new), update_modified=False
			)


def replace_identifier(text, old, new):
	import re

	return re.sub(r"(?<![A-Za-z0-9_])" + re.escape(old) + r"(?![A-Za-z0-9_])", new, text)
