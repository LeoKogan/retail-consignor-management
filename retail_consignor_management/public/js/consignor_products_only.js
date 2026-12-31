// Consignor stock drop-offs, consignor stock returns and adjustments offer only the products of the chosen consignor.
// The server checks the same when the document is saved.
// Each form loads this file again, so nothing may stay behind as a global.
(() => {
	const CONSIGNOR_PRODUCT_TABLES = {
		"Consignor Dropoff": { items_section: "product", product_name: "product_name" },
		"Consignor Return": { items: "product" },
		"Consignor Adjustment": { products: "product_name" },
	};

	// The list asks again for every letter typed, so show this once in a while.
	function ask_for_consignor(frm) {
		if (Date.now() - (frm.consignor_asked_at || 0) < 7000) return;
		frm.consignor_asked_at = Date.now();
		frappe.show_alert({ message: __("Choose the consignor first."), indicator: "orange" });
	}

	function limit_to_consignor(frm) {
		for (const [table, field] of Object.entries(CONSIGNOR_PRODUCT_TABLES[frm.doctype])) {
			frm.set_query(field, table, () => {
				if (!frm.doc.consignor) {
					ask_for_consignor(frm);
				}
				const filters = { email_id: frm.doc.consignor || "", has_variants: 0 };
				if (frm.doctype === "Consignor Dropoff") filters.approval_status = "Approved";
				return { filters };
			});
		}
	}

	// After a change of consignor, rows with somebody else's products can't be saved.
	async function remove_other_products(frm) {
		const consignor = frm.doc.consignor;
		const tables = CONSIGNOR_PRODUCT_TABLES[frm.doctype];
		const chosen = Object.entries(tables).flatMap(([table, field]) =>
			(frm.doc[table] || []).map((row) => row[field]).filter(Boolean)
		);
		if (!consignor || !chosen.length) return;
		const rows = await frappe.xcall("frappe.client.get_list", {
			doctype: "Consignor Product",
			filters: { name: ["in", [...new Set(chosen)]], email_id: consignor },
			limit_page_length: 0,
		});
		const own = rows.map((row) => row.name);
		if (frm.doc.consignor !== consignor) return; // changed again meanwhile
		const removed = new Set();
		for (const [table, field] of Object.entries(tables)) {
			for (const row of [...(frm.doc[table] || [])]) {
				if (row[field] && !own.includes(row[field])) {
					removed.add(row[field]);
					frappe.model.clear_doc(row.doctype, row.name);
				}
			}
			frm.refresh_field(table);
		}
		if (removed.size) {
			frm.dirty();
			frappe.show_alert({
				message: __("Removed {0} products of another consignor.", [removed.size]),
				indicator: "orange",
			});
		}
	}

	for (const doctype of Object.keys(CONSIGNOR_PRODUCT_TABLES)) {
		frappe.ui.form.on(doctype, { setup: limit_to_consignor, consignor: remove_other_products });
	}
})();
