# Templates

## HOLD_PRICE
Subject: Invoice {invoice_no} on hold: price differs from PO {po_number}

Dear {vendor_name} team,
Invoice {invoice_no} bills {sku} at Rs {billed_price} per unit; PO {po_number} agrees Rs {po_price}.
Please send a credit note for Rs {difference} or a corrected invoice at the PO price.
Accounts Payable, Kalinga Components

## HOLD_QTY
Subject: Invoice {invoice_no} on hold: quantity billed exceeds quantity received

Dear {vendor_name} team,
Invoice {invoice_no} bills {qty_billed} of {sku}; our goods receipt records {qty_received}.
We can pay for the received quantity now. Please confirm whether the balance will be delivered
or send a revised invoice.
Accounts Payable, Kalinga Components

## BLOCK_DUPLICATE
Subject: Invoice {invoice_no}: already paid

Dear {vendor_name} team,
Invoice {invoice_no} appears to duplicate invoice {original_no}, paid on {paid_date}
(reference {utr}). We will not process it again. Please let us know if this is in error.
Accounts Payable, Kalinga Components

## HOLD_TOTAL
Subject: Invoice {invoice_no}: total does not match line items

Dear {vendor_name} team,
The total on invoice {invoice_no} (Rs {stated}) differs from the sum of its lines and GST
(Rs {computed}). Please send a corrected invoice.
Accounts Payable, Kalinga Components
