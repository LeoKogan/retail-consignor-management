// Copyright (c) 2025, Nardo and contributors
// For license information, please see license.txt

frappe.ui.form.on("Store Consignor", {
    refresh: function(frm) {
        // Vend/Lightspeed integration buttons
        frm.add_custom_button(__('<i class="fa fa-fire" style="color:#b30000"></i> Consignor'), function() {
            window.open("https://crafted.retail.lightspeed.app/products/suppliers/" + frm.doc.consignor_vend_id);
        }, __("Vend"));

        frm.add_custom_button(__('<i class="fa fa-fire" style="color:#b30000"></i> Products'), function() {
            window.open(frm.doc.vend_product_supplier_link);
        }, __("Vend"));

        frm.add_custom_button(__('<i class="fa fa-fire" style="color:#b30000"></i> Sales'), function() {
            const today = new Date();
            const year = today.getFullYear();
            const month = String(today.getMonth() + 1).padStart(2, '0');
            const day = String(today.getDate()).padStart(2, '0');
            const hours = String(today.getHours()).padStart(2, '0');
            const minutes = String(today.getMinutes()).padStart(2, '0');
            const seconds = String(today.getSeconds()).padStart(2, '0');
            const selectedDate = `${year}-${month}-${day}T${hours}%3A${minutes}%3A${seconds}`;
            const url = "https://crafted.retail.lightspeed.app/reporting/summary?definition=%7B%22metric%22%3A%22total_revenue%22%2C%22constraints%22%3A%5B%7B%22id%22%3A%22" + frm.doc.consignor_vend_id + "%22%2C%22name%22%3A%22" + frm.doc.brand_name + "%22%2C%22type%22%3A%22supplier%22%2C%22exclude%22%3Afalse%7D%5D%2C%22granularity%22%3A%22month%22%2C%22periodType%22%3A%22unit_to_date%22%2C%22periodCount%22%3A4%2C%22selectedDate%22%3A%22" + selectedDate + "%22%2C%22startDate%22%3A%22" + selectedDate + "%22%2C%22endDate%22%3A%22" + selectedDate + "%22%2C%22order%22%3A%5B%7B%22metric%22%3A%22total_revenue%22%2C%22dimension%22%3A%22summary%22%2C%22direction%22%3A%22desc%22%2C%22alphabetical%22%3Afalse%2C%22period%22%3Anull%7D%5D%2C%22dateGrouping%22%3A%22none%22%2C%22productGrouping%22%3A%22all%22%2C%22options%22%3A%7B%22includeGiftCards%22%3Afalse%7D%2C%22optionalAggregates%22%3A%5B%5D%2C%22dimensionMetadata%22%3A%5B%5D%7D&id=sale-summary&type=prepared";
            window.open(url, "_blank");
        }, __("Vend"));

        // Instagram button (only if handle is present)
        if (frm.doc.instagram && frm.doc.instagram.trim() !== "") {
            let handle = frm.doc.instagram.trim();
            if (!handle.startsWith('@')) {
                handle = '@' + handle;
            }
            frm.add_custom_button(__('<i class="fa fa-instagram" style="color:purple"></i> ' + handle), function() {
                window.open("https://www.instagram.com/" + frm.doc.instagram.replace("@", ""));
            }, __("Social"));
        }

        // Website button (only if URL is present)
        if (frm.doc.website && frm.doc.website.trim() !== "") {
            let displayUrl = frm.doc.website.replace(/^https?:\/\//, '').replace(/\/$/, '');
            frm.add_custom_button(__('<i class="fa fa-globe" style="color:blue"></i> ' + displayUrl), function() {
                window.open(frm.doc.website);
            }, __("Social"));
        }

        // Stripe subscription button (if fees have stripe subscription)
        if (frm.doc.consignor_fees && frm.doc.consignor_fees.length > 0) {
            frm.doc.consignor_fees.forEach(function(fee) {
                if (fee.stripe_subscription_id && fee.stripe_subscription_id.trim() !== "") {
                    frm.add_custom_button(
                        __('<i class="fa fa-credit-card" style="color:green"></i> Stripe'),
                        function() {
                            window.open("https://dashboard.stripe.com/subscriptions/" + fee.stripe_subscription_id, "_blank");
                        },
                        __("Payments")
                    );
                }
            });
        }

        // ERPNext links
        frm.add_custom_button(__('<i class="fa fa-bars" style="color:black"></i> Sales Report'), function() {
            window.open("/app/consignor-sales-report?email_id=" + encodeURIComponent(frm.doc.email_id));
        }, __("Reports"));

        frm.add_custom_button(__('<i class="fa fa-bars" style="color:black"></i> Products'), function() {
            window.open("/app/consignor-product?email_id=" + encodeURIComponent(frm.doc.email_id));
        }, __("Reports"));
    }
});
