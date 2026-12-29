frappe.ui.form.on("Consignor Payout", {
	async consignor(frm) {
		if (!frm.doc.consignor) return;
		const { message } = await frappe.call(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_batch_payout.consignor_batch_payout.get_payout_choice",
			{ consignor: frm.doc.consignor }
		);
		if (message) set_choice(frm, message.payment_method, message.store_credit_percent);
	},

	payment_method(frm) {
		const all = frm.doc.payment_method === "Store Credit";
		if (all || frm.doc.store_credit_percent === 100) set_choice(frm, frm.doc.payment_method, all ? 100 : 0);
	},

	payout_as_store_credit(frm) {
		if (frm.doc.payout_as_store_credit) set_choice(frm, "Store Credit", 100);
		else if (frm.doc.store_credit_percent === 100) set_choice(frm, "", 0);
	},

	store_credit_percent(frm) {
		const percent = frm.doc.store_credit_percent;
		if (percent === 100) set_choice(frm, "Store Credit", 100);
		else if (frm.doc.payment_method === "Store Credit") set_choice(frm, "", percent);
	},
});

// The three fields say one thing together. Setting them at once keeps their events from undoing each other.
function set_choice(frm, payment_method, percent) {
	Object.assign(frm.doc, {
		payment_method,
		store_credit_percent: percent,
		payout_as_store_credit: percent === 100 ? 1 : 0,
	});
	frm.dirty();
	frm.refresh_fields();
}
