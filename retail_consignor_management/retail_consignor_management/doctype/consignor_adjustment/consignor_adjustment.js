frappe.ui.form.on("Consignor Adjustment", {
	refresh(frm) {
		frm.set_intro(null);
		if (frm.doc.legacy_stock_return || frm.doc.consignor_return) {
			frm.set_intro(
				__("This adjustment keeps the standard consignor stock return: the stock is removed and the consignor is not credited."),
				"blue"
			);
			return;
		}
		if (!frm.doc.responsibility) {
			frm.set_intro(__("Choose who is responsible for these products."), "orange");
			return;
		}
		const amount = format_currency(frm.doc.consignor_amount || 0);
		let message;
		if (frm.doc.docstatus === 2) {
			message = __("Cancelled. Responsibility: {0}. Original amount to consignor: {1}.", [
				__(frm.doc.responsibility),
				amount,
			]);
		} else if (frm.doc.responsibility === "Store") {
			message =
				frm.doc.docstatus === 1
					? __("Store responsible: stock removed, and {0} credited to the consignor.", [amount])
					: __("Store responsible: saving shows the amount to credit from the current price and consignor rate. Last saved amount: {0}.", [amount]);
		} else {
			message = __("Consignor responsible: stock is removed, and nothing is credited to the consignor.");
		}
		if (frm.doc.docstatus === 0 && !frm.is_new() && frm.is_dirty()) {
			message += " " + __("Save to update the amount.");
		}
		frm.set_intro(frappe.utils.escape_html(message), frm.doc.responsibility === "Store" ? "green" : "blue");
	},
	responsibility(frm) {
		if (frm.doc.responsibility === "Consignor" && frm.doc.docstatus === 0) {
			frm.set_value("consignor_amount", 0);
		}
		frm.trigger("refresh");
	},
});
