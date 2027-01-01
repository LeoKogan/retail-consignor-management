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
		if (frm.doc.inventory_count) {
			frm.trigger("show_count");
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
	show_count(frm) {
		frm.set_df_property("custom_source_warehouse", "label", __("Store"));
		frm.set_df_property("custom_source_warehouse", "description", __("The store that was counted."));
		const amount = format_currency(frm.doc.consignor_amount || 0);
		const waiting = frm.doc.docstatus === 0;
		let message;
		if (frm.doc.docstatus === 2) message = __("Cancelled.");
		else if (frm.doc.stock_change === "Add") {
			const deducted = format_currency(Math.abs(frm.doc.consignor_amount || 0));
			if (frm.doc.responsibility === "Store")
				message = waiting
					? __("A store count found extra pieces. Approving adds them to the stock and deducts {0} from the consignor's balance. Choose Consignor under Responsibility to deduct nothing.", [deducted])
					: __("Extra pieces from a store count were added to the stock, and {0} was deducted from the consignor's balance.", [deducted]);
			else
				message = waiting
					? __("A store count found extra pieces. Approving adds them to the stock and deducts nothing.")
					: __("Extra pieces from a store count were added to the stock. Nothing was deducted.");
		}
		else if (frm.doc.responsibility === "Store")
			message = waiting
				? __("A store count found missing pieces. Approving removes them from the stock and credits {0} to the consignor. Choose Consignor under Responsibility to credit nothing.", [amount])
				: __("Missing pieces from a store count were removed from the stock, and {0} was credited to the consignor.", [amount]);
		else
			message = waiting
				? __("A store count found missing pieces. Approving removes them from the stock and credits nothing.")
				: __("Missing pieces from a store count were removed from the stock. Nothing was credited.");
		const differ = (frm.doc.count_comparison || []).filter((row) => row.record_difference).length;
		if (differ && waiting) {
			message += " " + __("Before the count, {0} of these products already had a different stock on the consignor's record than on the Item. See the comparison below.", [differ]);
		}
		if (waiting && frm.is_dirty()) message += " " + __("Save to update the amount.");
		frm.set_intro(frappe.utils.escape_html(message), differ && waiting ? "orange" : "blue");
	},
	responsibility(frm) {
		if (frm.doc.responsibility === "Consignor" && frm.doc.docstatus === 0) {
			frm.set_value("consignor_amount", 0);
		}
		frm.trigger("refresh");
	},
});
