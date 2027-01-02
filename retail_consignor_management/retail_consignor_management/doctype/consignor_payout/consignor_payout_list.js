frappe.listview_settings["Consignor Payout"] = {
	onload(listview) {
		if (!frappe.user.has_role("System Manager")) return; // the files hold bank details
		listview.page.add_inner_button(__("Export for bank"), () => {
			const names = listview.get_checked_items(true);
			if (!names.length) {
				frappe.msgprint(__("Tick at least one payout."));
				return;
			}
			frappe.require("/assets/retail_consignor_management/js/payout_export.js", () => {
				retail_consignor_management.payout_export.open({ names });
			});
		});
	},
};
