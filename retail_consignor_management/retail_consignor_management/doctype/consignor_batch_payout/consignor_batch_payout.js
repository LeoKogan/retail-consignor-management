frappe.ui.form.on('Consignor Batch Payout', {
	onload: function(frm) {
		if (frm.is_new() && !frm.doc.minimum_balance) {
			frappe.db.get_single_value('Consignor Settings', 'minimum_payout_amount')
				.then((minimum) => minimum && frm.set_value('minimum_balance', minimum));
		}
	},

	refresh: function(frm) {
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__('Fetch Eligible Consignors'), function() {
				frm.trigger('fetch_consignors');
			});
		}
	},

	fetch_eligible_consignors: function(frm) {
		frm.trigger('fetch_consignors');
	},

	fetch_consignors: function(frm) {
		frappe.call({
			method: 'retail_consignor_management.retail_consignor_management.doctype.consignor_batch_payout.consignor_batch_payout.fetch_eligible_consignors',
			args: {
				minimum_balance: frm.doc.minimum_balance || 0
			},
			callback: function(r) {
				if (r.message && r.message.length > 0) {
					frm.clear_table('consignors');
					r.message.forEach(function(c) {
						let row = frm.add_child('consignors');
						row.consignor = c.consignor;
						row.consignor_name = c.consignor_name;
						row.account_balance = c.account_balance;
						row.payout_amount = c.payout_amount;
						row.payment_method = c.payment_method;
						row.payout_as_store_credit = c.payout_as_store_credit;
					});
					frm.refresh_field('consignors');
					frappe.msgprint(__('Found {0} eligible consignors', [r.message.length]));
				} else {
					frappe.msgprint(frm.doc.minimum_balance ? __('No consignors found with balance >= {0}', [frm.doc.minimum_balance]) : __('No consignors have a balance above zero.'));
				}
			}
		});
	},

	include_store_credit_option: function(frm) {
		frm.refresh_field('consignors');
	}
});

frappe.ui.form.on('Consignor Batch Payout Item', {
	payout_amount: function(frm, cdt, cdn) {
		frm.trigger('calculate_totals');
	},

	payment_method: function(frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		row.payout_as_store_credit = row.payment_method === 'Store Credit' ? 1 : 0;
		frm.refresh_field('consignors');
	},

	payout_as_store_credit: function(frm, cdt, cdn) {
		let row = locals[cdt][cdn];
		if (row.payout_as_store_credit) {
			row.payment_method = 'Store Credit';
		} else if (row.payment_method === 'Store Credit') {
			row.payment_method = '';
		}
		frm.refresh_field('consignors');
		frm.trigger('calculate_totals');
	},

	consignors_remove: function(frm) {
		frm.trigger('calculate_totals');
	}
});
