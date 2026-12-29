# Sample data for Data Import

These CSV files load anonymized consignor records into a fresh Frappe v16 / ERPNext v16 site through **Data Import**. Every identity, phone number, address, and email is a fictional test value.

Dates use Monday **2026-12-28** as day 0, matching the offsets in the source sample dataset.

## Prerequisites

1. Install ERPNext v16, Frappe HR (`hrms`), the Retail Store app (`retail_store`) and this app, in that order, then run `bench --site <site> migrate`.
2. Complete the ERPNext setup wizard, or create:
   - Company **CRAFTED** with abbreviation **CGS**
   - Default currency CAD and country Canada
3. Confirm these ERPNext masters exist (the setup wizard creates them):
   - Item Group **All Item Groups**
   - UOMs **Unit**, **Gram**, **Centimeter**
   - Price List **Standard Selling**
   - Country **Canada**
4. Create three warehouses for company CRAFTED. ERPNext names them with the company abbreviation:
   - `CFM West - CGS`
   - `CFM South - CGS`
   - `Lake Bonavista - CGS`
5. Create a Website User for portal testing:
   - Email: `consignor@craftedgoods.ca`
   - First name: Test
   - Last name: Consignor
   - User Type: **Website User**
   - Role: **Consignor**
   - Send Welcome Email: unchecked
   - Set a password on the User record yourself. These files contain no passwords; never add one.
6. Open **Consignor Settings**, set Company to **CRAFTED**, and optionally set the default outlet to `CFM West - CGS`. To offer only the three warehouses above, create a group warehouse named **Retail**, set it as their parent, and select it as **Outlet Warehouse Group**. Leave **Post ERPNext Stock Entries** unchecked unless you also want Material Receipts / Issues.
7. In **Data Import**, leave **Don't Send Emails** checked. Import as **Insert New Records**.

If a DocType does not appear in the Data Import list, open it in **Customize Form** and enable **Allow Import**.

## Import order

Import the files in this order. Parent rows come first; extra child-table rows leave every parent column blank.

| Step | File | DocType | Submit After Importing |
| --- | --- | --- | --- |
| 1 | `01_consignor_category.csv` | Consignor Category | No |
| 2 | `02_item_group.csv` | Item Group | No |
| 3 | `03_brand.csv` | Brand | No |
| 4 | `04_store_consignor.csv` | Store Consignor | No |
| 5 | `05_item.csv` | Item | No |
| 6 | `06_consignor_product.csv` | Consignor Product | No |
| 7 | `07_item_price.csv` | Item Price | No |
| 8 | `08_consignor_dropoff.csv` | Consignor Dropoff | No |
| 9 | `09_consignor_product_sale.csv` | Consignor Product Sale | No |
| 10 | `10_consignor_ledger_entry.csv` | Consignor Ledger Entry | No |
| 11 | `11_consignor_sales_report.csv` | Consignor Sales Report | No |
| 12 | `12_consignor_payout.csv` | Consignor Payout | No (leave Draft) |
| 13 | `13_consignor_return.csv` | Consignor Return | No |
| 14 | `14_consignor_applicant.csv` | Consignor Applicant | No |
| 15 | `15_consignor_product_with_variants.csv` | Consignor Product | No |
| 16 | `16_consignor_product_variant.csv` | Consignor Product | No |
| 17 | `17_consignor_fee.csv` | Consignor Fee | No (leave Draft) |

`05_item.csv` includes one **Item Defaults** child row per Item (`Company (Item Defaults)`, `Default Warehouse (Item Defaults)`).

`04_store_consignor.csv`, `08_consignor_dropoff.csv`, `11_consignor_sales_report.csv`, `13_consignor_return.csv`, `14_consignor_applicant.csv`, `15_consignor_product_with_variants.csv`, `16_consignor_product_variant.csv`, and `17_consignor_fee.csv` use Frappe child-table headers such as `Product (Items)` and blank parent columns on later child rows.

## After import

- Store Consignor `04` links portal user `consignor@craftedgoods.ca`. Sign in at `/login` to open `/consignor/home`.
- Products `TESTC-001` through `TESTC-004` are **Approved**. `TESTC-005` stays **Pending Manager Approval** so approval can be tested.
- `TESTC-003` has its own consignor rate of 60%. The other products leave the rate at 0, so they use the consignor's overall rate of 50%.
- `TESTC-RING` has three variants by size and color. Approve `TESTC-RING` to approve its variants with it; this creates the ERPNext template Item, its variant Items and their prices. `TESTC-RING-M-GOLD` has its own 60% rate.
- Drop-offs `DROP-2026-00001`, `DROP-2026-00002`, and `DROP-2026-00003` are **Received** drafts, because the first workflow state sets their status. Leave **Submit After Importing** unchecked so they stay drafts.
- Return `RET-2026-00001` is **Approved** and creates a Consignor Adjustment on save. Return `RET-2026-00002` is **Pending Approval**. Before importing file 13, approve `DROP-2026-00001` in Desk, or the approved return fails because there is no stock to return. The imported IDs do not advance the numbering: set the current value of `DROP-2026-` to 3 and `RET-2026-` to 2 in **Document Naming Settings**, or new records fail with "already exists". While `RET-2026-00002` is pending, new drop-offs and drop-off approvals for this consignor are blocked. Approve or reject it as a Consignor Manager to continue.
- Payout `PAY-consignor@craftedgoods.ca--0001` stays **Draft**. Check **Submit After Importing** only if you want the payout submitted (that deducts the consignor account balance).
- Fee `FEE-2026-00001` stays **Draft**: three months of rent for two locations and a shelf. Submit it to take $225.00 off the balance, which then goes below zero. Cancel it to give the money back. The imported ID does not advance the numbering: set the current value of `FEE-2026-` to 1 in **Document Naming Settings** before you create another fee.
- Applicants: `applicant1@example.com` is **Received** and `applicant2@example.com` is **Terms Shared**; importing it sends no email. Set either record to **Accepted** or **Contract Signed** to test conversion into a Brand, Store Consignor, and website user.

## Column format

Headers match Frappe v16 Data Import templates:

- Parent columns use the DocField **label** (`Category Name`, `Email Address`, `Dropoff Date`).
- Child columns use **`Field Label (Table Label)`** (`Quantity (Items)`).
- Dates are `YYYY-MM-DD`. Datetimes are `YYYY-MM-DD HH:MM:SS`.
- Check fields use `1` / `0`.
- Select values match the DocType options exactly (`e-transfer`, `e-Transfer`, `Pending Approval`).

Stable IDs are set on sales, drop-offs, ledger entries, the sales report, the payout, and returns so later files can link to them.

## Validate locally

```bash
python3 scripts/validate_sample_data.py
```

The script parses every CSV, checks headers against the DocType fields on this branch, checks Select options, and scans for placeholder-only contact data.
