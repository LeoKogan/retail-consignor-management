// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on('Consignor Contract', {
    setup: function(frm) {
        // Filter brand_name to only show Consignor Applicants with status 'Replied'
        frm.set_query('brand_name', function() {
            return {
                filters: [
                    ['status', '=', 'Replied']
                ]
            };
        });
    }
});
