frappe.listview_settings["Consignor Payout"] = {
	onload(listview) {
		if (!frappe.user.has_role("System Manager")) return; // the files hold bank details
		listview.page.add_inner_button(__("E-transfer workbook"), () => export_selected(listview, "etransfer"));
		listview.page.add_inner_button(__("EFT file"), () => export_selected(listview, "eft"));
	},
};

function export_selected(listview, kind) {
	const names = listview.get_checked_items(true);
	if (!names.length) {
		frappe.msgprint(__("Tick at least one payout."));
		return;
	}
	frappe.utils.open_url_post(
		"/api/method/retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout.download_payment_file",
		{ names, kind }
	);
}
