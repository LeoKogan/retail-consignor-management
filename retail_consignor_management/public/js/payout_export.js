// "Export for bank" for consignor payouts: pick a Payout Export Format and download the file.
frappe.provide("retail_consignor_management.payout_export");

retail_consignor_management.payout_export.METHOD =
	"retail_consignor_management.payout_export.";

retail_consignor_management.payout_export.open = function (opts) {
	const api = retail_consignor_management.payout_export.METHOD;
	frappe.call({
		method: api + "get_export_choices",
		args: { names: opts.names || null, batch: opts.batch || null },
		callback(r) {
			const info = r.message;
			if (!info) return;
			if (!info.formats.length) {
				frappe.msgprint(__("No payout export format is enabled. Create one under Payout Export Format."));
				return;
			}
			if (info.not_submitted.length) {
				frappe.msgprint(__("Only submitted payouts can be exported. Not submitted or cancelled: {0}", [info.not_submitted.join(", ")]));
				return;
			}
			const dialog = new frappe.ui.Dialog({
				title: __("Export for bank"),
				fields: [
					{
						fieldname: "export_format",
						fieldtype: "Select",
						label: __("Format"),
						options: info.formats.map((f) => f.name).join("\n"),
						default: info.default || "",
						description: __("{0} payout(s), paid by {1}.", [info.names.length, info.methods.join(", ")]),
					},
					{
						fieldname: "all_formats",
						fieldtype: "Check",
						label: __("All formats as a zip (one file per payment method)"),
						default: info.mixed && !info.default ? 1 : 0,
						depends_on: "eval:1",
					},
				],
				primary_action_label: __("Download"),
				primary_action(values) {
					const send = (confirm) => {
						frappe.utils.open_url_post("/api/method/" + api + "export_payouts", {
							names: JSON.stringify(info.names),
							export_format: values.all_formats ? "" : values.export_format || "",
							all_formats: values.all_formats ? 1 : 0,
							confirm: confirm ? 1 : 0,
						});
						dialog.hide();
					};
					if (!values.all_formats && !values.export_format) {
						frappe.msgprint(__("Choose an export format."));
						return;
					}
					if (info.exported.length) {
						const list = info.exported
							.map((e) => frappe.utils.escape_html(e.name + (e.format ? " (" + e.format + (e.on ? ", " + e.on : "") + ")" : "")))
							.join("<br>");
						frappe.confirm(
							__("These payouts were already exported:") + "<br>" + list + "<br><br>" + __("Export them again?"),
							() => send(true)
						);
						return;
					}
					send(false);
				},
			});
			dialog.show();
		},
	});
};
