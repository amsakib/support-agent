# Order cleaning report

- Rows read: 185
- Orders loaded: 184
- Of those, on hold for a human: 31

An order on hold can still be looked up. Every action on it goes to a human.

## Fixed

| Field | Rows | Example | Line |
|---|---|---|---|
| order_date | 46 | '4 Dec 2026' read as 2026-12-04 | 2 |
| order_date | 61 | '07/12/2026' read as 2026-12-07 | 3 |
| phone | 48 | 01XXX-XXXXXX rewritten as +8801XXXXXXXXX | 4 |
| phone | 51 | 01XXXXXXXXX rewritten as +8801XXXXXXXXX | 3 |
| phone | 35 | 8801XXXXXXXXX rewritten as +8801XXXXXXXXX | 6 |

Slash dates are read as day/month: the first number goes past 12 in this export and the second never does.

## Rejected

| Line | Brand | Order | Field | Detail |
|---|---|---|---|---|
| 7 | aurora | ORD-1005 | total_bdt | '-13600' is not a valid total; value dropped, order on hold |
| 72 | bytekart | ORD-1010 | order_date | '31/11/2026' is not a real date; value dropped, order on hold |
| 182 | aurora | ORD-1010 | row | exact repeat of line 12, dropped |

## Could not decide

| Line | Brand | Order | Field | Detail |
|---|---|---|---|---|
| 7 | aurora | ORD-1005 | row | same customer, item, quantity and day as ORD-1044 (paid by card); both on hold |
| 12 | aurora | ORD-1010 | status | status is ''; order on hold |
| 14 | aurora | ORD-1012 | status | status is ''; order on hold |
| 25 | aurora | ORD-1023 | status | status is ''; order on hold |
| 34 | aurora | ORD-1032 | status | status is ''; order on hold |
| 36 | aurora | ORD-1034 | status | status is ''; order on hold |
| 46 | aurora | ORD-1044 | row | same customer, item, quantity and day as ORD-1005 (paid by bKash); both on hold |
| 47 | aurora | ORD-1045 | status | status is ''; order on hold |
| 48 | aurora | ORD-1046 | status | status is ''; order on hold |
| 50 | aurora | ORD-1048 | status | status is ''; order on hold |
| 58 | aurora | ORD-1056 | status | status is ''; order on hold |
| 76 | bytekart | ORD-1014 | status | status is ''; order on hold |
| 76 | bytekart | ORD-1014 | row | same customer, item, quantity and day as ORD-1015 (paid by card); both on hold |
| 77 | bytekart | ORD-1015 | status | status is ''; order on hold |
| 77 | bytekart | ORD-1015 | row | same customer, item, quantity and day as ORD-1014 (paid by card); both on hold |
| 82 | bytekart | ORD-1020 | status | status is ''; order on hold |
| 83 | bytekart | ORD-1021 | status | status is ''; order on hold |
| 94 | bytekart | ORD-1032 | status | status is ''; order on hold |
| 96 | bytekart | ORD-1034 | status | status is ''; order on hold |
| 98 | bytekart | ORD-1036 | status | status is ''; order on hold |
| 109 | bytekart | ORD-1047 | status | status is ''; order on hold |
| 111 | bytekart | ORD-1049 | status | status is ''; order on hold |
| 112 | bytekart | ORD-1050 | row | same customer, item, quantity and day as ORD-1056 (paid by COD); both on hold |
| 118 | bytekart | ORD-1056 | row | same customer, item, quantity and day as ORD-1050 (paid by bKash); both on hold |
| 130 | greenleaf | ORD-1008 | status | status is ''; order on hold |
| 137 | greenleaf | ORD-1015 | status | status is ''; order on hold |
| 138 | greenleaf | ORD-1016 | status | status is ''; order on hold |
| 152 | greenleaf | ORD-1030 | status | status is ''; order on hold |
| 162 | greenleaf | ORD-1040 | status | status is ''; order on hold |
| 164 | greenleaf | ORD-1042 | status | status is ''; order on hold |
| 166 | greenleaf | ORD-1044 | status | status is ''; order on hold |
| 174 | greenleaf | ORD-1052 | status | status is ''; order on hold |

## Prices

Total divided by quantity, for each of the 9 products. Each has the same price in all of its orders.

aurora ORD-1005 has no valid total. At that price it would be 13600. That is a guess, so the order stays on hold.
