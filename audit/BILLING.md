# Issue and verify a service invoice

ATLAS Audit is MIT licensed. A separate agreement can cover deployment, support
or ongoing reviews. The application has no license lock, usage callback or
embedded price. The integrations below support a fixed monthly fee starting this
month, or a base fee plus capped usage after month-end. Use one method per
workspace and month. Customers can run ATLAS without either.

The command line runs on two separate systems. Keep all seller credentials off
the customer's host. Use the installed wheel in both places. Begin in Stripe test
mode with an existing test customer. These examples use illustrative cents, fake
IDs and a placeholder fingerprint. Replace every order field from the agreement.

## Establish the identities

1. On the installation, run `./atlas public-key > atlas-public.pem` (or
   `atlas-audit public-key`). The owner finds the workspace UUID and key ID under
   **Usage**. Supply them and the public PEM to the seller over an approved channel.
2. On a protected seller workstation, run the commands below once. Store the
   private key and the invoice register on backed-up encrypted storage.
3. Share only `seller-public.pem`. The operator must verify the printed
   fingerprint through a separate channel before pinning the key. Independently
   verify the buyer public key as well.

```bash
umask 077
atlas-audit seller-init --directory ./merchant
```

On the customer host, use the actual SHA-256 fingerprint in `SELLER_ID`.

```bash
./atlas trust-seller --fingerprint "$SELLER_ID" < seller-public.pem
```

For the Python service, substitute `atlas-audit` for `./atlas`. Trust is explicit
and one key is pinned per installation. The command refuses replacement.
Treat a seller key change as a new, independently verified trust decision.

## Prepare an order without editing JSON

Open the trusted `ATLAS-Orders.html` from the distribution on the seller
workstation. This standalone form needs a current browser with Ed25519 support.
Enter the buyer’s workspace UUID and public key ID from **Usage**. Select the
independently obtained public `atlas-public.pem`. The form compares the key
fingerprint locally. Never select a private key. Confirm the workspace and
Stripe customer ID against the agreement separately.

Choose fixed or metered terms. Enter USD amounts in dollars, with up to two
decimal places. The form converts them to integer cents. Estimated units let
you check the monthly cap without recording the estimate in the order. A fixed
order defaults to test mode. Changing an input clears any live confirmation.
Metered orders select the payment mode later, on the seller workstation.

**Save order JSON** downloads `service-order.json` or `metered-order.json`.
Keep the terms private. Verify the values and file name before using the
commands below. The form does not sign an offer, create an invoice or contact
the customer. The examples below also show how to prepare these files by hand.

## Fixed fee from the first month

Save the following shape as `service-order.json` on the seller workstation.
Use the agreed *inclusive* term. The example amount is USD 10.45 for testing.

```json
{
  "schema": "atlas.audit/service-order/v1",
  "customer": "cus_TestAccount",
  "purchase_order": "PO-123",
  "workspace": "11111111-1111-4111-8111-111111111111",
  "key": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
  "start": "2026-12",
  "end": "2027-11",
  "currency": "USD",
  "monthly_cents": 1045,
  "live": false
}
```

Create a signed offer offline. Send `offer.json` through your regular procurement
channel. The original order stays under the seller's control.

```bash
atlas-audit offer --public-key atlas-public.pem --order service-order.json \
  --notice-key merchant/seller.pem --out offer.json
```

The workspace owner chooses the month in **Usage**, uploads the offer and selects
**Review offer**. Compare the customer, fee, period, purchase order and seller key
with the agreement. **Download signed request** records the terms for that month.
It creates a local file carrying the workspace, month, seller, mode and order
digest. No cases or usage totals are included. The owner can decide whether to
provide this request to the seller. A request is needed for each month.
Practice workspaces and future months are ineligible.

On the seller workstation, name the returned file `request.json`. Use a Bash
array to keep the same inputs through calculation and invoicing.

```bash
args=(--public-key atlas-public.pem --order service-order.json --request request.json)
atlas-audit verify request.json --public-key atlas-public.pem
atlas-audit invoice "${args[@]}"
```

## Metered service after month-end

The owner or auditor chooses a closed UTC month under **Usage** and downloads
**Signed statement**. An actual submission counts each registered case, including
omissions. A support screening counts each proposal, including blocked ones.
Reviews, exports, gate checks and retries with the same credential, key and
payload add zero units. Customers share a statement explicitly. It contains
aggregates, a workspace UUID and a signed checkpoint. Keep the buyer's independent
verification key and the agreement on the seller system.

Use a seller-held `metered-order.json` with these fields instead of a service offer.

```json
{
  "schema": "atlas.audit/order/v1",
  "customer": "cus_TestAccount",
  "purchase_order": "PO-123",
  "workspace": "11111111-1111-4111-8111-111111111111",
  "key": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
  "start": "2026-12",
  "end": "2027-11",
  "currency": "USD",
  "monthly_cents": 1000,
  "included_units": 100,
  "unit_cents": 1,
  "monthly_cap_cents": 2000
}
```

```bash
args=(--public-key atlas-public.pem --order metered-order.json --usage usage.json)
atlas-audit verify usage.json --public-key atlas-public.pem
atlas-audit invoice "${args[@]}"
```

The subtotal is the lesser of the cap and the base fee plus the charge for
units above the allowance. Use whole cents. `invoice --preview` also accepts
practice and open-month usage for estimates only. A self-hosted operator controls
the signing system. Reconcile statements with customer records and the contract.

## Optional Stripe handoff

The previous commands work offline. The next commands contact Stripe only from
the seller workstation. Use a restricted key for the correct account with
access to the relevant invoices and invoice items. Keep it in a permissions-0600
file at `merchant/stripe.key`. Never put a secret on the command line. Start with
a restricted test key (`rk_test_…`). Unrestricted keys are rejected. Use separate directories for different Stripe accounts. Keep the
same persistent register for a given account across workers and retries.

```bash
stripe=(--secret-file merchant/stripe.key --register merchant/invoices.db)
atlas-audit stripe-draft "${args[@]}" "${stripe[@]}" \
  --seller-key merchant/seller-public.pem
```

This creates an **unsent manual draft** against the existing customer. The
default due date is 30 days after finalization. The command disables automatic
advancement and excludes pending invoice items. Verify the draft in Stripe.
Check the recipient, currency, amount, tax treatment, due date, account and
terms. Finalize manually only after approval. ATLAS has no auto-charge or
subscription job. The register blocks a second draft under different terms for
the same workspace-month and mode. After an interrupted attempt, reuse the
same register and inputs within 20 hours. Never delete the register to get
around a conflict.

If a **complete unsent draft** exists but its ID was never saved locally, look
up the candidate in the correct Stripe account. Reuse the original signed
inputs. The following preview only reads from Stripe. Include `--seller-key`
for a fixed-fee order.

```bash
match_args=("${args[@]}" "${stripe[@]}" --invoice-id "$INVOICE_ID" \
  --seller-key merchant/seller-public.pem)
atlas-audit stripe-reconcile "${match_args[@]}"
# After checking the preview against the signed order, set MATCH to its match field.
atlas-audit stripe-reconcile "${match_args[@]}" --confirm "$MATCH" --ticket OPS-18
```

The second command reads the invoice again and records the verified link and
ticket in the local register. Both commands check the customer, mode, order
metadata, currency, exact line descriptions and amounts, balances and total.
Neither command changes Stripe. Escalate missing, partial, adjusted or already
finalized drafts to the seller's billing team.

For a manually finalized open or fully paid invoice, read its current state and
create a seller-signed notice. Use a new filename for every notice.

```bash
atlas-audit stripe-notice "${args[@]}" "${stripe[@]}" \
  --notice-key merchant/seller.pem --out notice.json
```

The owner selects **Usage → Verify a seller invoice** for the relevant month.
Upload the original `offer.json` or `metered-order.json` and `notice.json`.
The installation matches the order, billing evidence, seller, mode, amount
and period. A notice is valid for up to seven days. A matching open invoice
has a private link to `invoice.stripe.com`. Only the customer can choose to
leave ATLAS, confirm the amount and complete payment on Stripe. Obtain a new
notice to record payment. An older open notice cannot replace a verified paid
state. Keep notices confidential. The event log stores digests and status,
without the hosted URL.

Live processing requires explicit `--live` on each Stripe command, a live key,
an approved agreement, and, for fixed fees, a matching `"live": true` order
signed with `offer --live`. Sandbox requests cannot be converted into live
fixed-fee invoices. No live payment is part of this release test.

This integration handles one USD subtotal. Partial payments, taxes, credits,
adjustments, refunds, disputes, alternative payment terms and unsupported link
formats require reconciliation in the merchant's billing system. A verified
notice captures the seller's last observation. Always check the current status
with the provider before paying or treating funds as settled.
