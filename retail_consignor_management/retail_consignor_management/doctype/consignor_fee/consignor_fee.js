// Copyright (c) 2026, Nardo and contributors
frappe.ui.form.on("Consignor Fee", {
	onload(frm) {
		if (!frm.is_new() || frm.doc.amended_from) return;
		frappe.db
			.get_single_value("Consignor Settings", "rent_gst_percent")
			.then((percent) => frm.set_value("gst_percent", percent || 0));
	},
	gst_percent: show_totals,
	items_remove: show_totals,
});

frappe.ui.form.on("Consignor Fee Item", {
	qty: show_totals,
	rate: show_totals,
});

// The server works the totals out again when the fee is saved.
function show_totals(frm) {
	(frm.doc.items || []).forEach((row) => (row.amount = flt(flt(row.qty) * flt(row.rate), 2)));
	const net = flt((frm.doc.items || []).reduce((sum, row) => sum + row.amount, 0), 2);
	const gst = flt((net * flt(frm.doc.gst_percent)) / 100, 2);
	frm.refresh_field("items");
	frm.set_value({ net_amount: net, gst_amount: gst, total_amount: flt(net + gst, 2) });
}
