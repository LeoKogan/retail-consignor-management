// Copyright (c) 2026, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on("Consignor Ledger Entry", {
	refresh(frm) {
		const { reference_doctype: doctype, reference_name: name, invoice_number: number } = frm.doc;
		if (frm.is_new() || !doctype || !name || !frappe.model.can_read(doctype)) return;
		const label = number ? __("Open sale {0}", [number]) : __("Open {0}", [name]);
		frm.add_custom_button(frappe.utils.escape_html(label), () => frappe.set_route("Form", doctype, name));
	},
});
