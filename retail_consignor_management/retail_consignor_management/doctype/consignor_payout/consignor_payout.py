import io
import json
import zipfile

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from retail_consignor_management.accounting import cancel_entry, record_payout
from retail_consignor_management.retail_consignor_management.doctype.consignor_fee.consignor_fee import (
    get_fees_since_last_payout,
)
from retail_consignor_management.stock import create_ledger_entry, reverse_balance_postings
from retail_consignor_management.store_credit import (
    add_payout,
    get_credit_part,
    get_money_part,
    get_split,
    set_choice,
    take_back_payout,
)


def validate_payout_allowed(consignor, amount, already_in_batch=0):
    """Refuse a payout that is not real money owed to the consignor (issue #40).

    A payout must be more than $0 and no more than what the consignor is owed now.
    Before this check, a payout of -$19.20 to a disabled consignor whose balance was -$19.20
    passed the "balance can't go below 0" check on submit and reset the balance to $0.
    That was a silent write-off. Nothing is ever written off automatically: a negative balance
    stays on the account until the accountant settles it by hand.

    A disabled consignor, or one who has left (Ended or Terminated), can still get a final
    payout of a positive balance. The amount rules alone prevent a negative balance from
    being cleared by a payout.

    already_in_batch: amounts of earlier rows of the same batch for this consignor, so two
    hand-added rows together can't pay more than the balance.
    """
    amount = flt(amount, 2)
    record = frappe.db.get_value(
        "Store Consignor", consignor,
        ["brand_name", "account_balance"],
        as_dict=True,
    ) if consignor else None
    if not record:
        frappe.throw(_("Choose a consignor for the payout."))
    name = record.brand_name or consignor

    if amount <= 0:
        frappe.throw(_("Payout refused: the payout amount for {0} is {1}. A payout must be more than $0. A negative balance is never cleared by a payout.").format(name, money(amount)))

    balance = flt(record.account_balance, 2)
    available = flt(balance - flt(already_in_batch), 2)
    # Historical backfills import payouts already made, which can exceed the recorded balance
    # (for example, GST or differences between old reports). Only those imports skip this limit.
    if amount > available and not frappe.flags.get("consignor_backfill"):
        frappe.throw(_("Payout refused: {0} is owed {1}, but the payout is {2}. A payout can't be more than the balance.").format(name, money(available), money(amount)))


def money(amount):
    """-$19.20 rather than $-19.20."""
    amount = flt(amount, 2)
    return ("-$" if amount < 0 else "$") + f"{abs(amount):.2f}"


class ConsignorPayout(Document):
    def validate(self):
        # Checked on every save and again on submit, for single payouts and for the payouts a batch creates.
        validate_payout_allowed(self.consignor, self.payout_amount)
        set_choice(self)
        self.calculate_store_credit()
        self.fees_deducted = get_fees_since_last_payout(self.consignor, self.name)
        self.amount_before_fees = flt(flt(self.payout_amount) + self.fees_deducted, 2)

    def calculate_store_credit(self):
        """Calculate store credit bonus if applicable."""
        settings = frappe.get_single("Consignor Settings")
        if self.store_credit_percent and not settings.enable_store_credit:
            frappe.throw(_("Store credit payouts are not enabled in Consignor Settings"))

        self.store_credit_amount, self.store_credit_bonus = get_split(
            self.payout_amount, self.store_credit_percent, settings.store_credit_bonus_percent
        )
        self.money_amount = get_money_part(self)
        self.total_credit_applied = flt(self.store_credit_amount + self.store_credit_bonus, 2)

    def on_submit(self):
        """Process the payout and update consignor balance."""
        self.status = "Pending"

        # Deduct from consignor account balance
        consignor = frappe.get_doc("Store Consignor", self.consignor)
        new_balance = flt(consignor.account_balance) - flt(self.payout_amount)

        # Last line of defence: a payout must be positive, so it can never raise a negative balance towards 0.
        # Historical backfills may take the recorded balance below 0; zero and negative payouts stay refused.
        if flt(self.payout_amount) <= 0 or (new_balance < 0 and not frappe.flags.get("consignor_backfill")):
            frappe.throw(_("Insufficient balance. Consignor has ${0} but payout is ${1}").format(
                consignor.account_balance, self.payout_amount
            ))

        frappe.db.set_value("Store Consignor", self.consignor, "account_balance", new_balance)

        if get_credit_part(self) > 0:
            add_payout(self)

        # Create ledger entry
        self.create_ledger_entry()
        record_payout(self)

        self.status = "Paid"
        frappe.db.set_value("Consignor Payout", self.name, "status", "Paid")

    def create_ledger_entry(self, cancelled=False):
        """Record the payout, or its cancellation, in the consignor's ledger. Each part has its own line."""
        credit, money = get_credit_part(self), get_money_part(self)
        parts = []
        if money or not credit:
            parts.append(("Payout", money, f"Payout via {self.payment_method}"))
        if credit:
            parts.append(("Store Credit", credit, f"Payout via Store Credit (plus ${flt(self.store_credit_bonus):.2f} bonus)"))
        for entry_type, amount, remarks in parts:
            create_ledger_entry(
                consignor=self.consignor,
                entry_type=entry_type,
                amount=amount if cancelled else -amount,
                reference_doctype=self.doctype,
                reference_name=self.name,
                remarks=f"Cancelled: {remarks}" if cancelled else remarks,
                posting_date=None if cancelled else self.payout_date,
            )

    def on_cancel(self):
        """Reverse only the payout amounts recorded in the consignor ledger."""
        def remarks(entry_type):
            if entry_type == "Store Credit":
                return f"Cancelled: Payout via Store Credit (plus ${flt(self.store_credit_bonus):.2f} bonus)"
            return f"Cancelled: Payout via {self.payment_method}"

        # Keep the money and store credit parts on separate lines.
        reversed_rows = reverse_balance_postings(self, remarks, separate_types=True)
        credit_restored = flt(sum(r["amount"] for r in reversed_rows if r["entry_type"] == "Store Credit"), 2)
        credit = get_credit_part(self)
        if credit > 0 and credit_restored > 0:
            # Store credit includes its bonus. Take back only the share that was still posted.
            if credit_restored == credit:
                take_back_payout(self)
            else:
                take_back_payout(self, amount=flt(flt(self.total_credit_applied) * credit_restored / credit, 2))

        cancel_entry(self)

        self.status = "Cancelled"
        frappe.db.set_value("Consignor Payout", self.name, "status", "Cancelled")


def _payment_header():
    """Bank file header from site_config.json; never stored in the repository."""
    header = frappe.conf.get("consignor_payout_header")
    if isinstance(header, str):
        header = json.loads(header)
    if not header:
        frappe.throw(
            "Payment file export is not configured. Set consignor_payout_header in the site configuration."
        )
    return header


def _names(names):
    if isinstance(names, str):
        names = json.loads(names)
    if not names:
        frappe.throw("Tick at least one payout.")
    return names


def _rows(names, kind):
    wanted = "e-Transfer" if kind == "etransfer" else "Direct Deposit"
    rows = frappe.get_all(
        "Consignor Payout",
        filters={"name": ["in", names]},
        fields=[
            "name", "consignor_name", "payout_date", "payment_method", "payout_amount",
            "payout_as_store_credit", "store_credit_amount",
            "etransfer_email", "bank_institution", "bank_transit", "bank_account",
        ],
        order_by="consignor_name asc",
    )
    if len(rows) != len(set(names)):
        frappe.throw("One or more selected rows could not be found.")
    wrong = [r.consignor_name for r in rows if r.payment_method != wanted]
    if wrong:
        frappe.throw(
            "These ticked rows are not {0} and were not included: {1}".format(wanted, ", ".join(wrong))
        )
    for r in rows:
        r.money = get_money_part(r)  # store credit never goes to the bank
    zero = [r.consignor_name for r in rows if r.money <= 0]
    if zero:
        frappe.throw("These ticked rows have no money to pay: " + ", ".join(zero))
    return rows


def _xlsx(rows):
    header = [
        "DrCr", "Amount", "PayeeName", "PayeeRef", "CustomerRefSundry",
        "FileAgreementID", "Type", "PayeeEmail", "SecurityQuestion", "SecurityAnswer", "Memo",
    ]
    agreement = _payment_header().get("agreement", "")
    data = [header]
    for i, r in enumerate(rows, start=1):
        name = (r.consignor_name or "")[:30]
        payout_month = frappe.utils.formatdate(r.payout_date, "MMMM YYYY") if r.payout_date else ""
        data.append([
            "C",
            round(r.money, 2),
            name,
            "X{0}{1:03d}".format(frappe.utils.now_datetime().strftime("%y-%m"), i),
            "",
            agreement,
            "EMT",
            r.etransfer_email or "",
            "Password Given:",
            "",  # Security answer left blank for user to fill
            "{0} Payment for consignment products sold by {1}".format(payout_month, r.consignor_name),
        ])

    def cell(col, row, value):
        ref = "{0}{1}".format(col, row)
        if isinstance(value, float):
            return '<c r="{0}"><v>{1:.2f}</v></c>'.format(ref, value)
        text = ("" if value is None else str(value)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return '<c r="{0}" t="inlineStr"><is><t>{1}</t></is></c>'.format(ref, text)

    letters = "ABCDEFGHIJK"
    body = []
    for ri, row in enumerate(data, start=1):
        cells = "".join(cell(letters[ci], ri, value) for ci, value in enumerate(row))
        body.append('<row r="{0}">{1}</row>'.format(ri, cells))
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>{0}</sheetData></worksheet>'
    ).format("".join(body))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>""")
        z.writestr("_rels/.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""")
        z.writestr("xl/workbook.xml", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="PayablesImport" sheetId="1" r:id="rId1"/></sheets></workbook>""")
        z.writestr("xl/_rels/workbook.xml.rels", """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>""")
        z.writestr("xl/worksheets/sheet1.xml", sheet)
    return buf.getvalue()


def _eft(rows):
    header = _payment_header()
    lines = [header["record_a"], header["record_y"]]
    total_cents = 0
    for i, r in enumerate(rows, start=1):
        cents = int(round(r.money * 100))
        total_cents += cents
        name = (r.consignor_name or "")[:30]
        ref = "X{0}{1:03d}".format(frappe.utils.now_datetime().strftime("%y-%m"), i)
        record = (
            "C718"
            + str(cents).rjust(10)
            + header["julian"]
            + str(r.bank_institution or "").zfill(3)[:3]
            + str(r.bank_transit or "").rjust(5)[:5]
            + str(r.bank_account or "").rjust(12)[:12]
            + name.rjust(30)
            + ref.rjust(19)
            + ref.rjust(15)
            + " "
        )
        if len(record) != 105:
            frappe.throw("EFT line for {0} is {1} characters, expected 105.".format(r.consignor_name, len(record)))
        if not r.bank_institution or not r.bank_transit or not r.bank_account:
            frappe.throw("Missing bank details for " + r.consignor_name)
        lines.append(record)
    # trailer matches the morning file: client id and file number are inside record_a
    record_a = header["record_a"]
    client = record_a[10:20]
    file_no = record_a[20:24]
    trailer = ("Z" + " " * 9 + client + file_no + "0" * 22 + str(total_cents).rjust(14) + str(len(rows)).rjust(8, "0")).ljust(105)
    lines.append(trailer)
    return ("\n".join(lines) + "\n").encode()


@frappe.whitelist()
def download_payment_file(names, kind):
    frappe.only_for("System Manager")
    if kind not in ("etransfer", "eft"):
        frappe.throw("Unknown file type.")
    rows = _rows(_names(names), kind)
    if kind == "etransfer":
        content = _xlsx(rows)
        filename = "{0}-Etransfer-selected.xlsx".format(frappe.utils.now_datetime().strftime("%Y-%m-%B"))
    else:
        content = _eft(rows)
        filename = "{0}-EFT-selected.txt".format(frappe.utils.now_datetime().strftime("%Y-%m-%B"))
    for r in rows:
        frappe.db.set_value("Consignor Payout", r.name, "already_exported", 1, update_modified=False)
    frappe.db.commit()
    frappe.local.response.filename = filename
    frappe.local.response.filecontent = content
    frappe.local.response.type = "download"
